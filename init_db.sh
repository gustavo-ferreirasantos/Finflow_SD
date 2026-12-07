#!/bin/sh
# Cria o banco e o usuário da aplicação (projetosd) no PostgreSQL.
# Rode UMA vez por ambiente, depois de:  cp .env.dev .env   (ou cp .env.prod .env)
# ATENÇÃO: como no script original, se o banco "projetosd" já existir ele é APAGADO e recriado.
#          Para pular a pergunta de confirmação: FORCE=1 sh ./init_db.sh
cd "$(dirname "$0")" || exit 1

[ -f .env ] || { echo "[erro] .env não existe. Rode:  cp .env.dev .env   (ou: cp .env.prod .env)"; exit 1; }

getenv() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }
ENV_NAME="$(getenv ENV_NAME)"
SECRETS_DIR="$(getenv SECRETS_DIR)"
[ -f "$SECRETS_DIR/pgapp_pass" ] || { echo "[erro] $SECRETS_DIR/pgapp_pass não existe (em prod: sh infra/prepare-prod.sh)"; exit 1; }
PGAPP_PASS="$(cat "$SECRETS_DIR/pgapp_pass")"

# Em produção o docker-compose.override.yml (que publica portas do banco/pgAdmin/web) NÃO deve ser usado.
DC="docker compose"
[ "$ENV_NAME" = "prod" ] && DC="docker compose -f docker-compose.yml"

$DC up -d --scale pgadmin=0 --scale web=0 --scale projetosd_db=1

echo "Aguardando o PostgreSQL..."
until docker exec postgres pg_isready -U postgres >/dev/null 2>&1; do sleep 2; done

EXISTS="$(docker exec postgres psql -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='projetosd'")"
if [ "$EXISTS" = "1" ] && [ "${FORCE:-0}" != "1" ]; then
    printf "O banco 'projetosd' já existe e será APAGADO. Digite 'sim' para continuar: "
    read ANS
    [ "$ANS" = "sim" ] || { echo "Cancelado."; exit 1; }
fi

docker exec -i postgres psql -U postgres -c "DROP DATABASE IF EXISTS projetosd"
docker exec -i postgres psql -U postgres -c "DROP USER IF EXISTS projetosd"
docker exec -i postgres psql -U postgres -c "CREATE DATABASE projetosd"
docker exec -i postgres psql -U postgres -c "CREATE USER projetosd WITH PASSWORD '$PGAPP_PASS'"
docker exec -i postgres psql -U postgres -c "GRANT ALL PRIVILEGES ON DATABASE projetosd to projetosd"
docker exec -i postgres psql -U postgres -d projetosd -c "GRANT ALL ON SCHEMA public TO projetosd"
echo "[ok] banco projetosd pronto (senha do usuário projetosd em $SECRETS_DIR/pgapp_pass)"
