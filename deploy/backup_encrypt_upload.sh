#!/usr/bin/env bash
# =============================================================================
# Copie chiffrée hors site d'une sauvegarde PostgreSQL Coolify
# =============================================================================
#
# À exécuter sur le VPS, en cron root, APRÈS la sauvegarde planifiée de Coolify.
# Le script ne produit pas de dump : il reprend le dernier dump écrit par
# Coolify dans /data/coolify/backups, le chiffre, puis l'envoie sur un stockage
# S3 compatible.
#
# Pourquoi ce script existe
# -------------------------
# Coolify sait planifier le dump et le copier vers S3, mais sa copie S3 n'est
# pas chiffrée côté client : le dump arrive lisible chez l'hébergeur du bucket.
# La base EEBC contient des données membres, dont des mineurs. Un dump en clair
# chez un tiers est une fuite en attente d'un bucket mal configuré ou d'une clé
# d'accès perdue.
#
# Ce que ce chiffrement protège, et ce qu'il ne protège pas
# ---------------------------------------------------------
# Protège : la copie distante. Qui obtient le fichier sans la passphrase n'a
#   qu'un bloc illisible.
# Ne protège pas : le VPS lui-même. La passphrase doit être lisible par le cron
#   pour tourner sans surveillance, donc un attaquant qui obtient root sur le
#   VPS obtient aussi la passphrase. Le chiffrement déplace le risque du
#   stockage tiers vers le VPS ; il ne le supprime pas.
#
# Conserver la passphrase AILLEURS que sur le VPS et que dans le bucket
# (gestionnaire de mots de passe). Passphrase perdue = sauvegardes perdues.
#
# Règle 3-2-1 : chaque fichier part vers DEUX stockages S3 compatibles, chez
# deux fournisseurs différents, en plus de la copie locale de Coolify. Le script
# échoue si la seconde destination manque (BACKUP_REQUIRE_SECONDARY=0 pour
# l'accepter temporairement, en connaissance de cause).
#
# Variables d'environnement requises (jamais dans le dépôt) :
#   BACKUP_PASSPHRASE          Passphrase de chiffrement.
#   BACKUP_S3_BUCKET           Bucket de la destination principale.
#   AWS_ACCESS_KEY_ID          Clé d'accès de la destination principale.
#   AWS_SECRET_ACCESS_KEY      Secret associé.
#   BACKUP_S3_SECONDARY_BUCKET             Bucket de la seconde destination
#   BACKUP_S3_SECONDARY_ACCESS_KEY_ID      (autre fournisseur, autre compte).
#   BACKUP_S3_SECONDARY_SECRET_ACCESS_KEY
# Optionnelles :
#   BACKUP_S3_ENDPOINT / BACKUP_S3_SECONDARY_ENDPOINT   Endpoints non AWS.
#   AWS_DEFAULT_REGION / BACKUP_S3_SECONDARY_REGION     Régions (défaut us-east-1).
#   BACKUP_S3_PREFIX           Préfixe des dumps (défaut eebc/postgres).
#   BACKUP_S3_MEDIA_PREFIX     Préfixe des archives médias (défaut eebc/media).
#   BACKUP_OBJECT_LOCK_DAYS    Verrou d'immuabilité (Object Lock, mode
#                              COMPLIANCE) posé sur chaque objet : personne,
#                              pas même le détenteur des clés, ne peut
#                              l'effacer avant ce délai. Le bucket doit avoir
#                              été créé avec Object Lock activé.
#   BACKUP_S3_LOCK / BACKUP_S3_SECONDARY_LOCK
#                              Verrouillage de chaque destination :
#       object  verrou COMPLIANCE par objet (en-têtes S3 Object Lock), pendant
#               BACKUP_OBJECT_LOCK_DAYS. Backblaze B2, Scaleway, AWS.
#       bucket  le bucket protège lui-même ses objets, par une règle de
#               rétention (Cloudflare R2 « Bucket lock rules », qui refuse les
#               en-têtes Object Lock). Rien n'est envoyé ni supprimé : la purge
#               revient au cycle de vie du bucket.
#       none    aucun verrou ; purge par le script après
#               BACKUP_REMOTE_RETENTION_DAYS.
#                              Défaut : object si BACKUP_OBJECT_LOCK_DAYS > 0,
#                              none sinon.
#   BACKUP_REMOTE_RETENTION_DAYS  Rétention distante sans Object Lock (défaut 90).
#   BACKUP_MAX_AGE_HOURS       Âge maximal du fichier source (défaut 48).
#   BACKUP_HEALTHCHECK_URL     Sonde « homme mort » (Healthchecks.io ou
#   BACKUP_MEDIA_HEALTHCHECK_URL  Uptime Kuma push) : pingée en cas de succès,
#                              /fail en cas d'échec. Sans ping attendu, la
#                              sonde alerte d'elle-même.
#   COOLIFY_BACKUP_DIR         Répertoire source (défaut /data/coolify/backups).
#
# Usage :
#   backup_encrypt_upload.sh                      dernier dump Coolify
#   backup_encrypt_upload.sh --dump FICHIER       dump donné
#   backup_encrypt_upload.sh --source F --kind media   archive médias
#   backup_encrypt_upload.sh --dry-run            chiffre et vérifie, n'envoie rien
#
# Voir docs/SAUVEGARDE_RESTAURATION.md
# =============================================================================

set -o errexit
set -o nounset
set -o pipefail

COOLIFY_BACKUP_DIR="${COOLIFY_BACKUP_DIR:-/data/coolify/backups}"
RETENTION_DAYS="${BACKUP_REMOTE_RETENTION_DAYS:-90}"
OBJECT_LOCK_DAYS="${BACKUP_OBJECT_LOCK_DAYS:-0}"
MAX_AGE_HOURS="${BACKUP_MAX_AGE_HOURS:-48}"
REQUIRE_SECONDARY="${BACKUP_REQUIRE_SECONDARY:-1}"
PRIMARY_REGION="${AWS_DEFAULT_REGION:-us-east-1}"

DUMP=""
DRY_RUN=0
KIND="postgres"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dump|--source) DUMP="$2"; shift 2 ;;
        --kind) KIND="$2"; shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help)
            # En-tête de commentaires : du titre jusqu'à la 3e ligne de « = ».
            awk '/^# =+$/ { if (++n == 3) exit } NR > 1' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "Option inconnue : $1" >&2; exit 2 ;;
    esac
done

case "$KIND" in
    postgres)
        BACKUP_S3_PREFIX="${BACKUP_S3_PREFIX:-eebc/postgres}"
        HEALTHCHECK_URL="${BACKUP_HEALTHCHECK_URL:-}" ;;
    media)
        BACKUP_S3_PREFIX="${BACKUP_S3_MEDIA_PREFIX:-eebc/media}"
        HEALTHCHECK_URL="${BACKUP_MEDIA_HEALTHCHECK_URL:-}"
        [[ -n "$DUMP" ]] || { echo "--kind media exige --source" >&2; exit 2; } ;;
    *) echo "--kind doit valoir postgres ou media" >&2; exit 2 ;;
esac

# Sonde « homme mort » : un succès la nourrit, un échec la déclenche tout de
# suite, et un cron qui ne tourne plus du tout la laisse expirer. Une erreur de
# réseau vers la sonde ne doit jamais faire échouer la sauvegarde elle-même.
ping_health() {
    [[ -n "$HEALTHCHECK_URL" && "$DRY_RUN" -eq 0 ]] || return 0
    command -v curl >/dev/null || return 0
    curl -fsS -m 10 --retry 3 --data-raw "${2:-}" "${HEALTHCHECK_URL%/}${1:-}" >/dev/null 2>&1 || true
}

# Un échec de sauvegarde doit être bruyant : le code de retour non nul est ce
# que le cron et la supervision observent.
fail() {
    echo "ERREUR SAUVEGARDE EEBC ($KIND): $*" >&2
    ping_health /fail "$*"
    exit 1
}

[[ -n "${BACKUP_PASSPHRASE:-}" ]] || fail "BACKUP_PASSPHRASE est requis"

DEFAULT_LOCK=none
if [[ "$OBJECT_LOCK_DAYS" -gt 0 ]]; then
    DEFAULT_LOCK=object
fi
PRIMARY_LOCK="${BACKUP_S3_LOCK:-$DEFAULT_LOCK}"
SECONDARY_LOCK="${BACKUP_S3_SECONDARY_LOCK:-$DEFAULT_LOCK}"
for lock in "$PRIMARY_LOCK" "$SECONDARY_LOCK"; do
    case "$lock" in
        object)
            [[ "$OBJECT_LOCK_DAYS" -gt 0 ]] \
                || fail "verrou « object » demandé sans BACKUP_OBJECT_LOCK_DAYS" ;;
        bucket|none) ;;
        *) fail "verrou inconnu : $lock (object, bucket ou none)" ;;
    esac
done
command -v openssl >/dev/null || fail "openssl est requis"

if [[ "$DRY_RUN" -eq 0 ]]; then
    [[ -n "${BACKUP_S3_BUCKET:-}" ]] || fail "BACKUP_S3_BUCKET est requis"
    command -v aws >/dev/null || fail "aws CLI est requis (apt install awscli)"
    if [[ -z "${BACKUP_S3_SECONDARY_BUCKET:-}" && "$REQUIRE_SECONDARY" != "0" ]]; then
        fail "BACKUP_S3_SECONDARY_BUCKET est requis : la règle 3-2-1 impose une seconde copie hors site, chez un autre fournisseur"
    fi
fi
ping_health /start

# ---------------------------------------------------------------------------
# 1. Dump source : le plus récent produit par Coolify
#    Le chemin exact d'une exécution Coolify contient l'équipe, la base et le
#    nom d'exécution : on ne le reconstruit pas, on prend le fichier le plus
#    récent de l'arborescence.
# ---------------------------------------------------------------------------
if [[ -z "$DUMP" ]]; then
    [[ -d "$COOLIFY_BACKUP_DIR" ]] || fail "répertoire introuvable : $COOLIFY_BACKUP_DIR"
    DUMP="$(find "$COOLIFY_BACKUP_DIR" -type f \
        \( -name '*.dmp' -o -name '*.sql' -o -name '*.gz' -o -name '*.backup' \) \
        -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n1 | cut -d' ' -f2-)"
    [[ -n "$DUMP" ]] || fail "aucun dump trouvé dans $COOLIFY_BACKUP_DIR"
fi

[[ -f "$DUMP" ]] || fail "dump introuvable : $DUMP"

DUMP_SIZE="$(wc -c <"$DUMP")"
# Un dump PostgreSQL utile n'est jamais minuscule : refuser un fichier tronqué
# plutôt que d'archiver un fichier vide avec un code de retour 0.
[[ "$DUMP_SIZE" -ge 4096 ]] || fail "dump suspect (${DUMP_SIZE} octets) : $DUMP"

# L'âge du dump est un contrôle de fraîcheur : un cron qui chiffre et renvoie
# le même vieux fichier chaque nuit ressemble à une sauvegarde qui fonctionne.
if [[ -n "$(find "$DUMP" -mmin +$((MAX_AGE_HOURS * 60)) 2>/dev/null)" ]]; then
    fail "le fichier source a plus de ${MAX_AGE_HOURS} h : $DUMP. La sauvegarde
planifiée qui le produit ne tourne probablement plus."
fi

echo "=== Copie chiffrée hors site ==="
echo "Dump source : $DUMP ($DUMP_SIZE octets)"

WORKDIR="$(mktemp -d)"
chmod 700 "$WORKDIR"
trap 'rm -rf "$WORKDIR"' EXIT

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BASENAME="$(basename "$DUMP")"
ENC="$WORKDIR/${STAMP}_${BASENAME}.enc"

# ---------------------------------------------------------------------------
# 2. Chiffrement
#    AES-256-CBC avec dérivation PBKDF2 : openssl est présent partout, sans
#    installation supplémentaire sur le VPS. Le nombre d'itérations élevé rend
#    une attaque par dictionnaire sur la passphrase coûteuse.
#    La passphrase passe par l'environnement, jamais en argument de commande
#    (la ligne de commande est lisible par tout utilisateur via /proc).
# ---------------------------------------------------------------------------
echo "--- Chiffrement (AES-256-CBC, PBKDF2)"
openssl enc -aes-256-cbc -salt -pbkdf2 -iter 600000 -md sha512 \
    -pass env:BACKUP_PASSPHRASE -in "$DUMP" -out "$ENC" \
    || fail "chiffrement impossible"

# ---------------------------------------------------------------------------
# 3. Contrôle de réversibilité AVANT envoi
#    Un fichier chiffré qui ne se déchiffre pas est un fichier perdu. On le
#    vérifie tout de suite, pendant que l'original est encore là.
# ---------------------------------------------------------------------------
echo "--- Contrôle de déchiffrement"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha512 \
    -pass env:BACKUP_PASSPHRASE -in "$ENC" -out "$WORKDIR/roundtrip" \
    || fail "le fichier chiffré ne se déchiffre pas"

if ! cmp -s "$DUMP" "$WORKDIR/roundtrip"; then
    fail "le déchiffrement ne redonne pas le dump d'origine"
fi
rm -f "$WORKDIR/roundtrip"
echo "Déchiffrement vérifié : identique à l'original"

if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "--dry-run : pas d'envoi S3. Fichier chiffré : $(wc -c <"$ENC") octets"
    exit 0
fi

# ---------------------------------------------------------------------------
# 4. Envoi vers chaque destination hors site
#    Chaque destination a ses propres identifiants, passés au seul sous-shell
#    qui l'utilise : une clé compromise n'ouvre qu'un des deux stockages.
# ---------------------------------------------------------------------------
OBJECT_NAME="$(basename "$ENC")"
KEY="${BACKUP_S3_PREFIX}/${OBJECT_NAME}"
LOCAL_ENC_SIZE="$(wc -c <"$ENC")"
# Content-MD5 : exigé par S3 pour poser un verrou Object Lock, et contrôle
# d'intégrité de bout en bout dans tous les cas.
CONTENT_MD5="$(openssl dgst -md5 -binary "$ENC" | openssl base64)"
# Empreinte du dump EN CLAIR, jointe à l'objet (métadonnée sha256). Le
# chiffrement AES-CBC n'authentifie pas le contenu : un fichier altéré peut
# encore se déchiffrer. verify_offsite_backup.sh compare cette empreinte après
# déchiffrement, avant toute restauration. Elle porte sur le clair, que seul le
# détenteur de la passphrase connaît : un fichier modifié ne peut pas être mis
# en accord avec elle.
PLAIN_SHA256="$(sha256sum "$DUMP" | cut -d' ' -f1)"

upload_to() {
    local label="$1" bucket="$2" endpoint="$3" key_id="$4" secret="$5" region="$6" lock="$7"
    (
        export AWS_ACCESS_KEY_ID="$key_id" AWS_SECRET_ACCESS_KEY="$secret" AWS_DEFAULT_REGION="$region"
        unset AWS_SESSION_TOKEN
        # Depuis la version 2.23, l'AWS CLI ajoute d'office une somme CRC
        # que tous les stockages compatibles n'acceptent pas (R2 refuse le
        # CRC32 sur un objet entier). Content-MD5 et la taille contrôlée plus
        # bas suffisent à vérifier l'intégrité.
        export AWS_REQUEST_CHECKSUM_CALCULATION=when_required
        export AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
        local args=()
        [[ -n "$endpoint" ]] && args+=(--endpoint-url "$endpoint")

        local lock_args=()
        if [[ "$lock" == object ]]; then
            lock_args=(--object-lock-mode COMPLIANCE
                --object-lock-retain-until-date "$(date -u -d "+${OBJECT_LOCK_DAYS} days" +%Y-%m-%dT%H:%M:%SZ)")
        fi

        echo "--- [$label] envoi vers s3://${bucket}/${KEY}"
        aws "${args[@]}" s3api put-object --bucket "$bucket" --key "$KEY" \
            --body "$ENC" --content-md5 "$CONTENT_MD5" --metadata "sha256=$PLAIN_SHA256" \
            "${lock_args[@]}" >/dev/null \
            || { echo "[$label] envoi impossible" >&2; exit 1; }

        local remote_size
        remote_size="$(aws "${args[@]}" s3api head-object --bucket "$bucket" --key "$KEY" \
            --query ContentLength --output text 2>/dev/null || echo 0)"
        if [[ "$remote_size" != "$LOCAL_ENC_SIZE" ]]; then
            echo "[$label] taille distante ($remote_size) différente de la locale ($LOCAL_ENC_SIZE)" >&2
            exit 1
        fi
        local remote_sha
        remote_sha="$(aws "${args[@]}" s3api head-object --bucket "$bucket" --key "$KEY" \
            --query Metadata.sha256 --output text 2>/dev/null || echo absent)"
        if [[ "$remote_sha" != "$PLAIN_SHA256" ]]; then
            echo "[$label] empreinte distante ($remote_sha) absente ou différente" >&2
            exit 1
        fi
        echo "[$label] objet vérifié : $remote_size octets, empreinte sha256 jointe"

        # Avec Object Lock, la purge revient à la règle de cycle de vie du
        # bucket : une suppression avant l'échéance serait refusée, et c'est
        # précisément la protection recherchée contre un rançongiciel.
        case "$lock" in
            object)
                echo "[$label] verrou COMPLIANCE ${OBJECT_LOCK_DAYS} j ; purge par le cycle de vie du bucket"
                exit 0 ;;
            bucket)
                echo "[$label] protégé par la règle de rétention du bucket ; purge par son cycle de vie"
                exit 0 ;;
        esac

        echo "[$label] rétention distante : $RETENTION_DAYS jours"
        local cutoff versioning
        cutoff="$(date -u -d "-${RETENTION_DAYS} days" +%Y-%m-%d)"
        versioning="$(aws "${args[@]}" s3api get-bucket-versioning --bucket "$bucket" \
            --query Status --output text 2>/dev/null || echo None)"
        if [[ "$versioning" == Enabled || "$versioning" == Suspended ]]; then
            # Sur un bucket versionné, delete-object sans VersionId ne pose
            # qu'un marqueur de suppression : la version reste stockée et
            # facturée. Chaque version expirée, marqueurs compris, est donc
            # supprimée par son identifiant.
            aws "${args[@]}" s3api list-object-versions --bucket "$bucket" --prefix "${BACKUP_S3_PREFIX}/" \
                --query "[Versions, DeleteMarkers][] | [?LastModified<='${cutoff}'].[Key, VersionId]" \
                --output text 2>/dev/null \
                | while read -r old_key version_id; do
                    [[ -n "$old_key" && "$old_key" != "None" && -n "$version_id" ]] || continue
                    echo "  [$label] suppression : $old_key (version $version_id)"
                    aws "${args[@]}" s3api delete-object --bucket "$bucket" --key "$old_key" \
                        --version-id "$version_id" >/dev/null || true
                done
            exit 0
        fi
        aws "${args[@]}" s3api list-objects-v2 --bucket "$bucket" --prefix "${BACKUP_S3_PREFIX}/" \
            --query "Contents[?LastModified<='${cutoff}'].Key" --output text 2>/dev/null \
            | tr '\t' '\n' | while read -r old_key; do
                [[ -n "$old_key" && "$old_key" != "None" ]] || continue
                echo "  [$label] suppression : $old_key"
                aws "${args[@]}" s3api delete-object --bucket "$bucket" --key "$old_key" >/dev/null || true
            done
    )
}

FAILED=()
upload_to principale "$BACKUP_S3_BUCKET" "${BACKUP_S3_ENDPOINT:-}" \
    "${AWS_ACCESS_KEY_ID:-}" "${AWS_SECRET_ACCESS_KEY:-}" "$PRIMARY_REGION" "$PRIMARY_LOCK" \
    || FAILED+=(principale)

if [[ -n "${BACKUP_S3_SECONDARY_BUCKET:-}" ]]; then
    upload_to secondaire "$BACKUP_S3_SECONDARY_BUCKET" "${BACKUP_S3_SECONDARY_ENDPOINT:-}" \
        "${BACKUP_S3_SECONDARY_ACCESS_KEY_ID:-}" "${BACKUP_S3_SECONDARY_SECRET_ACCESS_KEY:-}" \
        "${BACKUP_S3_SECONDARY_REGION:-us-east-1}" "$SECONDARY_LOCK" \
        || FAILED+=(secondaire)
fi

# Les deux destinations sont tentées même si la première échoue : une copie
# hors site vaut mieux qu'aucune. Le code de retour signale tout de même
# l'échec, pour que la sonde alerte.
if [[ ${#FAILED[@]} -gt 0 ]]; then
    fail "destination(s) en échec : ${FAILED[*]}"
fi

ping_health "" "$KIND $OBJECT_NAME $LOCAL_ENC_SIZE octets"

echo
echo "=== Copie chiffrée hors site terminée ($KIND) ==="
echo "$KEY"
echo
echo "Rappel : cette copie n'est une sauvegarde que si elle a été restaurée."
echo "Vérification : deploy/verify_offsite_backup.sh (mensuel, automatique)"
