#!/usr/bin/env bash
# Instala el MCP de Inverso en una VM Linux (Debian/Ubuntu) de un solo paso.
#
#   curl -fsSL https://raw.githubusercontent.com/santisg1991/inverso-madkat/claude/focused-bell-qgmaer/deploy/instalar-vm.sh | sudo bash
#
# Hace: Docker + swap, clona el repo, pide la contraseña de inverso_admin,
# genera el token, levanta ZeroTier + MCP + HTTPS, te muestra el nodo a
# autorizar en ZeroTier y, al final, la URL para añadir en Claude.
set -euo pipefail

REPO="https://github.com/santisg1991/inverso-madkat.git"
BRANCH="${BRANCH:-claude/focused-bell-qgmaer}"
DIR="/opt/inverso-mcp"
NETWORK_ID="af415e486f8c2dab"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" -ne 0 ]; then
  echo "Ejecuta con sudo." >&2
  exit 1
fi

say "1/6 Instalando Docker y git"
if ! command -v docker >/dev/null; then
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl git openssl >/dev/null
  curl -fsSL https://get.docker.com | sh >/dev/null
fi
command -v git >/dev/null || apt-get install -y -qq git >/dev/null

# Las VM pequeñas (1 GB) necesitan swap para construir la imagen.
if ! swapon --show | grep -q .; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

say "2/6 Descargando el código"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch -q origin "$BRANCH" && git -C "$DIR" checkout -q -B "$BRANCH" FETCH_HEAD
else
  git clone -q -b "$BRANCH" "$REPO" "$DIR"
fi
cd "$DIR"

say "3/6 Configuración"
IP="$(curl -fsS -H 'Metadata-Flavor: Google' \
  http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip 2>/dev/null \
  || curl -fsS https://api.ipify.org)"
DOMAIN="${IP//./-}.sslip.io"

if [ ! -f .env ]; then
  # Se lee de /dev/tty para que funcione también con "curl ... | sudo bash".
  read -r -s -p "Contraseña de SQL Server para inverso_admin: " SQLPASS </dev/tty; echo
  TOKEN="$(openssl rand -base64 33 | tr '+/' '-_' | tr -d '=')"
  umask 077
  cat > .env <<EOF
SQLSERVER_HOST=192.168.193.176
SQLSERVER_PORT=1433
SQLSERVER_USER=inverso_admin
SQLSERVER_PASSWORD=${SQLPASS}
SQLSERVER_DATABASE=inverso
SQLSERVER_MAX_ROWS=500
SQLSERVER_QUERY_TIMEOUT=120
MCP_ACCESS_MODE=admin
MCP_AUDIT_TABLE=dbo.Auditoria_Cambios_Manuales
MCP_TRANSPORT=http
MCP_AUTH_TOKEN=${TOKEN}
EOF
  umask 022
else
  echo "Ya existe .env: se conserva (bórralo y vuelve a ejecutar para cambiar contraseña o token)."
fi
TOKEN="$(grep '^MCP_AUTH_TOKEN=' .env | cut -d= -f2-)"

cat > deploy/.env <<EOF
DOMAIN=${DOMAIN}
ZEROTIER_NETWORK_ID=${NETWORK_ID}
EOF

say "4/6 Levantando ZeroTier + MCP + HTTPS (la primera vez tarda unos minutos)"
cd deploy
docker compose up -d --build

say "5/6 ZeroTier"
NODE=""
for _ in $(seq 1 30); do
  NODE="$(docker compose exec -T zerotier zerotier-cli info 2>/dev/null | awk '{print $3}')" && [ -n "$NODE" ] && break
  sleep 2
done
cat <<EOF

  Esta VM es el nodo ZeroTier:  ${NODE:-<no se pudo leer>}

  Autorízalo ahora en https://my.zerotier.com/network/${NETWORK_ID}
  (Members -> Refresh -> marca "Auth" en ${NODE:-ese nodo} y ponle nombre "VM MCP nube").

EOF

say "6/6 Esperando a que la VM llegue a SQL Server (autoriza el nodo mientras tanto)"
OK=""
for _ in $(seq 1 120); do
  if curl -fsS "https://${DOMAIN}/healthz?db=1" 2>/dev/null | grep -q '"db":"ok"'; then OK=1; break; fi
  sleep 5
done

if [ -n "$OK" ]; then
  cat <<EOF

  ✅ LISTO. El MCP llega a la base 'inverso' con permisos de administración.

  Añádelo en Claude.ai -> Ajustes -> Conectores -> Añadir conector personalizado:

      Nombre: Inverso
      URL:    https://${DOMAIN}/${TOKEN}/mcp

  Claude Code:
      claude mcp add --transport http inverso "https://${DOMAIN}/mcp" --header "Authorization: Bearer ${TOKEN}"

  Esa URL da acceso total a la base: no la compartas.
EOF
else
  cat <<EOF

  ⚠️  Aún no llega a SQL Server. Revisa:
    - Que el nodo ${NODE:-de esta VM} esté autorizado en ZeroTier.
    - Estado:  cd ${DIR}/deploy && docker compose exec zerotier zerotier-cli listnetworks
    - Detalle: curl "https://${DOMAIN}/healthz?db=1"
  Cuando esté OK, vuelve a ejecutar este script para ver la URL del conector.
EOF
fi
