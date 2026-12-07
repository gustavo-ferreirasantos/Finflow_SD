#!/bin/sh
# Prepara a VM de produção (rodar UMA vez, como usuário normal; usa sudo):
#   - pastas de dados em /mnt/data (pgdata, backups, ssl)
#   - pasta /secrets com senhas ALEATÓRIAS (não sobrescreve arquivos que já existem)
set -e
S="${1:-/secrets}"

sudo mkdir -p /mnt/data/pgdata /mnt/data/backups /mnt/data/ssl
sudo mkdir -p "$S" && sudo chown "$(id -u):$(id -g)" "$S"

put() {  # put <arquivo> <valor>
    if [ ! -f "$S/$1" ]; then printf '%s' "$2" > "$S/$1"; fi
    chmod 644 "$S/$1"
}
put postgres_pass     "$(openssl rand -hex 16)"
put pgapp_pass        "$(openssl rand -hex 16)"
put pgadmin_pass      "$(openssl rand -hex 12)"
put django_secret_key "$(openssl rand -hex 32)"
put email_pass        ""      # senha SMTP (Pessoa 2): preencha depois, se for enviar e-mail real

echo "[ok] /mnt/data e $S prontos."
echo "     senha do pgAdmin : $(cat "$S/pgadmin_pass")"
echo "     senha do banco   : $(cat "$S/pgapp_pass")   (usuário projetosd)"
