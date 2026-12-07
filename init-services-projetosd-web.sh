#!/bin/sh
# Entrypoint do container "web".
#  - espera o PostgreSQL (projetosd_db)
#  - aplica as migrations
#  - IS_PRODUCTION=1: collectstatic + Gunicorn (porta 8000)
#  - desenvolvimento: runserver (porta 8000, com reload)

python3 - <<'PY'
import os, socket, sys, time
host, port = os.getenv("PG_HOST", "projetosd_db"), 5432
for i in range(60):
    try:
        socket.create_connection((host, port), 2).close()
        print("[web] PostgreSQL disponivel em %s:%s" % (host, port))
        sys.exit(0)
    except OSError:
        print("[web] aguardando PostgreSQL (%d/60)..." % (i + 1))
        time.sleep(2)
sys.exit("[web] PostgreSQL indisponivel")
PY
[ $? -eq 0 ] || exit 1

python3 manage.py migrate --noinput || exit 1

case "$(echo "${IS_PRODUCTION:-0}" | tr 'A-Z' 'a-z')" in
    1|true|t|yes|y)
        python3 manage.py collectstatic --noinput || exit 1
        exec gunicorn --config gunicorn-cfg.py finflow.wsgi:application
        ;;
    *)
        exec python3 manage.py runserver 0.0.0.0:8000
        ;;
esac
