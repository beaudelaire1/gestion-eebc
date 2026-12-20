#!/usr/bin/env bash
# =============================================================================
# Vérification d'une sauvegarde PostgreSQL EEBC par restauration réelle
# =============================================================================
#
# Restaure un dump dans une base JETABLE, puis vérifie que l'application Django
# reconnaît le schéma restauré (migrate --check + check). La base jetable est
# supprimée à la fin.
#
# Pourquoi ce script plutôt que « Import backup » de Coolify : l'import de
# Coolify restaure dans la base elle-même et peut écraser les données et les
# identifiants. Il ne permet pas de choisir une base cible jetable pour un
# PostgreSQL. Vérifier une sauvegarde avec lui reviendrait à écraser la
# production pour savoir si la production est récupérable.
#
# Une sauvegarde jamais restaurée n'est pas une sauvegarde.
#
# Usage :
#   ./deploy/restore_postgres_check.sh --dump /chemin/dump.dmp --container pg-xxxx
#   ./deploy/restore_postgres_check.sh --dump d.dmp --container pg-xxxx \
#       --django-container web-xxxx
#   BACKUP_PASSPHRASE=... ./deploy/restore_postgres_check.sh --dump d.dmp.enc \
#       --decrypt --container pg-xxxx
#
# Voir docs/SAUVEGARDE_RESTAURATION.md
# =============================================================================

set -o errexit
set -o nounset
set -o pipefail

DUMP=""
CONTAINER=""
TARGET_DB="eebc_restore_check"
DECRYPT=0
KEEP=0
DJANGO_CONTAINER=""
DJANGO_LOCAL=0
PG_SUPERUSER=""

usage() {
    cat <<'EOF'
Vérifie une sauvegarde PostgreSQL EEBC en la restaurant dans une base jetable.

  ./deploy/restore_postgres_check.sh --dump /chemin/dump.dmp --container pg-xxxx
  ./deploy/restore_postgres_check.sh --dump d.dmp --container pg-xxxx \
      --django-container web-xxxx
  BACKUP_PASSPHRASE=... ./deploy/restore_postgres_check.sh --dump d.dmp.enc \
      --decrypt --container pg-xxxx

Options :
  --dump FICHIER          Dump à vérifier (obligatoire).
  --container NOM         Conteneur Docker PostgreSQL cible (obligatoire sauf
                          --no-docker).
  --no-docker             Utiliser psql/pg_restore locaux et les variables PG*.
  --target-db NOM         Nom de la base jetable (défaut eebc_restore_check).
  --user NOM              Super-utilisateur PostgreSQL (défaut $POSTGRES_USER
                          du conteneur, sinon $PGUSER).
  --decrypt               Déchiffrer le dump avec BACKUP_PASSPHRASE.
  --django-container NOM  Vérifier le schéma depuis ce conteneur applicatif.
  --django-local          Vérifier le schéma avec le Python courant.
  --keep                  Conserver la base jetable (pour inspection).
  -h, --help              Cette aide.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dump) DUMP="$2"; shift 2 ;;
        --container) CONTAINER="$2"; shift 2 ;;
        --no-docker) CONTAINER="-"; shift ;;
        --target-db) TARGET_DB="$2"; shift 2 ;;
        --user) PG_SUPERUSER="$2"; shift 2 ;;
        --decrypt) DECRYPT=1; shift ;;
        --django-container) DJANGO_CONTAINER="$2"; shift 2 ;;
        --django-local) DJANGO_LOCAL=1; shift ;;
        --keep) KEEP=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Option inconnue : $1" >&2; usage >&2; exit 2 ;;
    esac
done

fail() { echo "ÉCHEC VÉRIFICATION SAUVEGARDE EEBC: $*" >&2; exit 1; }

[[ -n "$DUMP" ]] || fail "--dump est obligatoire"
[[ -f "$DUMP" ]] || fail "dump introuvable : $DUMP"
[[ -n "$CONTAINER" ]] || fail "--container ou --no-docker est obligatoire"

if [[ "$TARGET_DB" == "postgres" ]]; then
    fail "--target-db postgres écraserait la base applicative. Choisir un nom jetable."
fi

WORKDIR="$(mktemp -d)"
cleanup() {
    rm -rf "$WORKDIR"
    if [[ "$KEEP" -eq 0 && "${DB_CREATED:-0}" -eq 1 ]]; then
        echo "--- Suppression de la base jetable $TARGET_DB"
        run_psql postgres -c "DROP DATABASE IF EXISTS \"$TARGET_DB\";" >/dev/null 2>&1 || true
    fi
}

# ---------------------------------------------------------------------------
# Accès PostgreSQL : soit par docker exec dans le conteneur Coolify, soit par
# les clients locaux. Le mot de passe n'est jamais passé en argument.
# ---------------------------------------------------------------------------
run_psql() {
    local db="$1"; shift
    if [[ "$CONTAINER" == "-" ]]; then
        psql --username "$PG_SUPERUSER" --dbname "$db" --no-password \
            --set ON_ERROR_STOP=1 -At "$@"
    else
        docker exec -i "$CONTAINER" psql --username "$PG_SUPERUSER" \
            --dbname "$db" --no-password --set ON_ERROR_STOP=1 -At "$@"
    fi
}

# Les dumps sont transmis par l'entrée standard : rien n'est copié dans le
# conteneur, et aucun chemin hôte n'a besoin d'être monté.
pipe_pg_restore() {
    local db="$1"
    if [[ "$CONTAINER" == "-" ]]; then
        pg_restore --username "$PG_SUPERUSER" --dbname "$db" --no-password \
            --no-owner --no-privileges --exit-on-error
    else
        docker exec -i "$CONTAINER" pg_restore --username "$PG_SUPERUSER" \
            --dbname "$db" --no-password --no-owner --no-privileges --exit-on-error
    fi
}

pipe_psql_stdin() {
    local db="$1"
    if [[ "$CONTAINER" == "-" ]]; then
        psql --username "$PG_SUPERUSER" --dbname "$db" --no-password \
            --set ON_ERROR_STOP=1 -q
    else
        docker exec -i "$CONTAINER" psql --username "$PG_SUPERUSER" \
            --dbname "$db" --no-password --set ON_ERROR_STOP=1 -q
    fi
}

if [[ -z "$PG_SUPERUSER" ]]; then
    if [[ "$CONTAINER" == "-" ]]; then
        PG_SUPERUSER="${PGUSER:-postgres}"
    else
        PG_SUPERUSER="$(docker exec "$CONTAINER" sh -c 'printf %s "$POSTGRES_USER"' 2>/dev/null || true)"
        PG_SUPERUSER="${PG_SUPERUSER:-postgres}"
    fi
fi

trap cleanup EXIT

echo "=== Vérification de sauvegarde EEBC ==="
echo "Dump          : $DUMP"
echo "Taille        : $(wc -c <"$DUMP") octets"
if [[ "$CONTAINER" == "-" ]]; then
    echo "PostgreSQL    : clients locaux (variables PG* de l'environnement)"
else
    echo "PostgreSQL    : conteneur $CONTAINER"
fi
echo "Utilisateur   : $PG_SUPERUSER"
echo "Base jetable  : $TARGET_DB"

# ---------------------------------------------------------------------------
# 1. Déchiffrement éventuel
# ---------------------------------------------------------------------------
PLAIN="$DUMP"
if [[ "$DECRYPT" -eq 1 ]]; then
    [[ -n "${BACKUP_PASSPHRASE:-}" ]] || fail "BACKUP_PASSPHRASE est requis avec --decrypt"
    echo "--- Déchiffrement"
    PLAIN="$WORKDIR/dump.plain"
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha512 \
        -pass env:BACKUP_PASSPHRASE -in "$DUMP" -out "$PLAIN" \
        || fail "déchiffrement impossible (passphrase incorrecte ou fichier altéré)"
fi

# ---------------------------------------------------------------------------
# 2. Détection du format
# ---------------------------------------------------------------------------
MAGIC="$(head -c 5 "$PLAIN" | od -An -tx1 | tr -d ' \n')"
if [[ "$MAGIC" == 1f8b* ]]; then
    echo "--- Format : gzip, décompression"
    gunzip -c "$PLAIN" >"$WORKDIR/dump.sql" || fail "décompression gzip impossible"
    PLAIN="$WORKDIR/dump.sql"
    MAGIC="$(head -c 5 "$PLAIN" | od -An -tx1 | tr -d ' \n')"
fi

FORMAT="sql"
if [[ "$MAGIC" == "5047444d50" ]]; then
    FORMAT="custom"   # en-tête « PGDMP » de pg_dump --format=custom
fi
echo "--- Format détecté : $FORMAT"

if [[ "$FORMAT" == "sql" ]] && grep -qiE '^(CREATE ROLE|\\connect )' "$PLAIN"; then
    fail "ce dump semble produit par pg_dumpall (toutes les bases). Il recrée les
bases et les rôles et ne se restaure pas dans une base jetable : utiliser une
instance PostgreSQL jetable, ou configurer la sauvegarde Coolify sur la seule
base applicative. Voir docs/SAUVEGARDE_RESTAURATION.md."
fi

# ---------------------------------------------------------------------------
# 3. Base jetable
# ---------------------------------------------------------------------------
echo "--- Création de la base jetable $TARGET_DB"
run_psql postgres -c "DROP DATABASE IF EXISTS \"$TARGET_DB\";" >/dev/null
run_psql postgres -c "CREATE DATABASE \"$TARGET_DB\";" >/dev/null
DB_CREATED=1

# ---------------------------------------------------------------------------
# 4. Restauration
# ---------------------------------------------------------------------------
echo "--- Restauration"
if [[ "$FORMAT" == "custom" ]]; then
    pipe_pg_restore "$TARGET_DB" <"$PLAIN" || fail "pg_restore a échoué"
else
    pipe_psql_stdin "$TARGET_DB" <"$PLAIN" || fail "psql a échoué"
fi

# ---------------------------------------------------------------------------
# 5. Contrôles de contenu
# ---------------------------------------------------------------------------
echo "--- Contrôles de contenu"
TABLES="$(run_psql "$TARGET_DB" -c \
    "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';")"
echo "Tables publiques        : $TABLES"
[[ "${TABLES:-0}" -gt 0 ]] || fail "aucune table restaurée"

HAS_MIGRATIONS="$(run_psql "$TARGET_DB" -c \
    "SELECT count(*) FROM information_schema.tables
     WHERE table_schema='public' AND table_name='django_migrations';")"
[[ "$HAS_MIGRATIONS" == "1" ]] || fail "table django_migrations absente du dump"

MIGRATIONS="$(run_psql "$TARGET_DB" -c "SELECT count(*) FROM django_migrations;")"
echo "Migrations appliquées   : $MIGRATIONS"
[[ "${MIGRATIONS:-0}" -gt 0 ]] || fail "django_migrations est vide"

for table in accounts_user members_member core_site; do
    count="$(run_psql "$TARGET_DB" -c \
        "SELECT count(*) FROM information_schema.tables
         WHERE table_schema='public' AND table_name='$table';")"
    if [[ "$count" == "1" ]]; then
        rows="$(run_psql "$TARGET_DB" -c "SELECT count(*) FROM \"$table\";")"
        echo "Lignes $table : $rows"
    else
        echo "Table $table absente (à expliquer si elle devait être présente)"
    fi
done

# ---------------------------------------------------------------------------
# 6. L'application reconnaît-elle le schéma restauré ?
#    migrate --check sort en erreur s'il reste une migration à appliquer :
#    c'est la preuve que le dump correspond bien au code déployé.
# ---------------------------------------------------------------------------
# PYTHON_BIN permet de viser un interpréteur précis hors conteneur (par exemple
# ./.venv/Scripts/python.exe en poste de développement). Dans le conteneur
# applicatif, « python » est le bon choix et reste la valeur par défaut.
PYTHON_BIN="${PYTHON_BIN:-python}"

django_check() {
    echo "--- Contrôle Django sur la base restaurée"
    "$@" "$PYTHON_BIN" manage.py migrate --check \
        || fail "migrate --check a échoué : le schéma restauré ne correspond pas au code"
    "$@" "$PYTHON_BIN" manage.py check \
        || fail "manage.py check a échoué sur la base restaurée"
    echo "Django : schéma restauré conforme au code (aucune migration en attente)"
}

if [[ -n "$DJANGO_CONTAINER" ]]; then
    # On ne reconstruit pas l'URL à partir de ses morceaux : un mot de passe
    # contenant « @ », « / » ou « : » casserait l'analyse. On remplace seulement
    # le nom de base dans l'URL que le conteneur utilise déjà, en conservant
    # identifiants, hôte, port et paramètres tels quels.
    APP_URL="$(docker exec "$DJANGO_CONTAINER" sh -c 'printf %s "${DATABASE_URL:-}"')"
    [[ -n "$APP_URL" ]] || fail "DATABASE_URL absente de $DJANGO_CONTAINER"
    URL_QUERY=""
    URL_BASE="$APP_URL"
    if [[ "$APP_URL" == *\?* ]]; then
        URL_QUERY="?${APP_URL#*\?}"
        URL_BASE="${APP_URL%%\?*}"
    fi
    RESTORED_URL="${URL_BASE%/*}/${TARGET_DB}${URL_QUERY}"
    django_check docker exec -e "DATABASE_URL=$RESTORED_URL" -i "$DJANGO_CONTAINER"
elif [[ "$DJANGO_LOCAL" -eq 1 ]]; then
    [[ -n "${RESTORE_CHECK_DATABASE_URL:-}" ]] \
        || fail "RESTORE_CHECK_DATABASE_URL est requis avec --django-local"
    django_check env "DATABASE_URL=$RESTORE_CHECK_DATABASE_URL"
else
    echo "--- Contrôle Django non demandé (--django-container ou --django-local)"
    echo "    La restauration seule ne prouve pas que le code sait lire ce schéma."
fi

echo
echo "=== SAUVEGARDE VÉRIFIÉE ==="
echo "Dump restauré dans $TARGET_DB : $TABLES tables, $MIGRATIONS migrations."
if [[ "$KEEP" -eq 1 ]]; then
    echo "Base jetable conservée : $TARGET_DB (à supprimer après inspection)."
fi
