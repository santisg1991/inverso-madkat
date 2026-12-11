# inverso-mcp-server (versión nube)

Servidor MCP de **solo lectura** para la base SQL Server **`inverso`** (producción),
que corre en la PC `GS_IEP` (`GS_IEP\SQLEXPRESS`) y solo es alcanzable por
**ZeroTier** (red `Inverso_AI`, id `AF415E486F8C2DAB`).

Es la réplica del MCP anterior (`MCP INVERSO`, v0.2.0, que corría en local por
`stdio`), ahora con un segundo modo: **servidor remoto por HTTPS**, para usarlo
desde Claude.ai (web/móvil), Claude Code o Claude Desktop sin instalar nada en
cada equipo.

```
Claude (web / Code / Desktop)
        │  HTTPS + token
        ▼
VM en la nube ── Caddy (TLS) ── MCP (:8000) ── ZeroTier ──► GS_IEP:1433 (SQL Server)
```

## Herramientas (iguales que antes)

- `list_schemas()` — esquemas con tablas/vistas visibles.
- `list_tables(schema=None)` — tablas (máx. 500).
- `list_views(schema=None)` — vistas (máx. 500).
- `describe_table(table_name, schema=None)` — columnas, tipos y nulabilidad.
- `run_query(sql, max_rows=None)` — solo `SELECT` / `WITH` en T-SQL. Se rechazan
  INSERT/UPDATE/DELETE, DDL, `EXEC`, `SELECT ... INTO`, `OPENROWSET`, `xp_*`/`sp_*`
  y el apilado de varias sentencias. Devuelve `row_count`, `truncated` y `rows`;
  el máximo de filas lo acota `SQLSERVER_MAX_ROWS` (200 por defecto).

Estas cinco nunca confirman nada (cada conexión termina con `ROLLBACK`).

### Modo administración (`MCP_ACCESS_MODE=admin`)

Con la cuenta `inverso_admin` (`db_owner` de `inverso`) se añade:

- `execute_sql(sql, descripcion, tabla_afectada="(varias)", confirmar=false, max_rows=None)`
  — cualquier T-SQL: `INSERT/UPDATE/DELETE/MERGE`, `CREATE OR ALTER PROCEDURE`,
  `EXEC sp_calcular_fact_movimientos ...`, etc. Admite varios lotes separados por `GO`.
  - `confirmar=false` (por defecto): **simulación**. Ejecuta todo, devuelve filas
    afectadas y resultados, y hace `ROLLBACK`.
  - `confirmar=true`: aplica con `COMMIT` y deja un registro en
    `dbo.Auditoria_Cambios_Manuales` (tabla, tipo de cambio, descripción, filas y
    el SQL completo en `DETALLE_JSON`) **en la misma transacción**: si la auditoría
    falla, no se aplica nada.
  - Cualquier error hace `ROLLBACK` de todo el lote.

Es el mismo patrón que usabas a mano (p. ej. `fix_articulo_4701.py`: comprobar
conteos, aplicar en una transacción y auditar). Con `MCP_ACCESS_MODE=readonly`
la herramienta no existe y el servidor queda como el MCP anterior.

## Qué cambia respecto a la versión anterior

| | v0.2 (local) | v0.3 (nube) |
|---|---|---|
| Transporte | `stdio` | `stdio` **o** Streamable HTTP (`MCP_TRANSPORT=http`) |
| Dónde corre | cada PC, con `.venv` e `instalar.ps1` | una VM con Docker Compose |
| ZeroTier | instalado en cada PC | solo en la VM (contenedor `zerotier`) |
| Escritura | no | `execute_sql` en modo admin (simulación + auditoría) |
| Seguridad extra | — | token obligatorio, HTTPS, `/healthz` |
| Concurrencia | 1 cliente | consultas en hilos, servidor sin estado |

La lógica de las herramientas y el filtro de SQL (`sql_guard.py`) son los mismos.

## Despliegue en la nube

### Opción rápida: Google Cloud (gratis) + script

1. En <https://console.cloud.google.com/compute/instancesAdd> crea una VM:
   **e2-micro**, región **us-east1 / us-central1 / us-west1** (entra en el nivel
   gratuito), disco **Debian 12** de 30 GB estándar, y en *Firewall* marca
   **Permitir tráfico HTTP** y **Permitir tráfico HTTPS**.
2. Pulsa **SSH** junto a la VM y pega:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/santisg1991/inverso-madkat/claude/focused-bell-qgmaer/deploy/instalar-vm.sh | sudo bash
   ```

   Te pide la contraseña de `inverso_admin`, muestra el nodo ZeroTier de la VM
   (autorízalo en el panel) y, cuando llega a SQL Server, imprime la URL del
   conector para Claude.

### Opción manual (cualquier proveedor)

Necesitas una VM Linux pequeña con Docker (GCP e2-small, AWS t3.small,
Hetzner CX22, DigitalOcean 1 GB… cualquiera vale) con los puertos **80** y
**443** abiertos. Cloud Run / Lambda no sirven: ZeroTier necesita `/dev/net/tun`.

1. **Clona el repo en la VM** y crea los dos archivos de configuración:

   ```bash
   git clone https://github.com/santisg1991/inverso-madkat.git && cd inverso-madkat
   ```

   ```bash
   cp .env.example .env && cp deploy/.env.example deploy/.env
   ```

   - En `.env`: `SQLSERVER_USER=inverso_admin` y su contraseña (la de tu gestor
     de contraseñas / `prompt_mcp_laptop_personal.txt`), `MCP_ACCESS_MODE=admin`
     y un `MCP_AUTH_TOKEN` nuevo:

     ```bash
     python3 -c "import secrets; print(secrets.token_urlsafe(32))"
     ```

   - En `deploy/.env`: `DOMAIN`. Sin dominio propio usa `sslip.io`
     (IP `34.1.2.3` → `DOMAIN=34-1-2-3.sslip.io`).

2. **Levanta los servicios**:

   ```bash
   cd deploy && docker compose up -d --build
   ```

3. **Autoriza la VM en ZeroTier** (solo la primera vez). Mira el id del nodo:

   ```bash
   docker compose exec zerotier zerotier-cli info
   ```

   y autorízalo en <https://my.zerotier.com/network/AF415E486F8C2DAB>. Comprueba
   que la red aparece con estado `OK`:

   ```bash
   docker compose exec zerotier zerotier-cli listnetworks
   ```

4. **Prueba**:

   ```bash
   curl "https://$DOMAIN/healthz?db=1"
   ```

   Debe responder `{"status":"ok","db":"ok"}`. Si `db` da error, casi siempre
   es ZeroTier (nodo sin autorizar) o el firewall de `GS_IEP`.

## Conectar Claude

URL del servidor: `https://<DOMAIN>/mcp` con cabecera `Authorization: Bearer <token>`,
o bien `https://<DOMAIN>/<token>/mcp` para clientes que solo aceptan una URL.

- **Claude.ai (web, móvil, Desktop)** → Ajustes → Conectores → *Añadir conector
  personalizado* → URL `https://<DOMAIN>/<token>/mcp`.
- **Claude Code**:

  ```bash
  claude mcp add --transport http inverso "https://<DOMAIN>/mcp" --header "Authorization: Bearer <token>"
  ```

Trata la URL con token como una contraseña: quien la tenga puede leer la base.
Para revocar el acceso, cambia `MCP_AUTH_TOKEN` en `.env` y ejecuta
`docker compose up -d` en `deploy/`.

## Uso local (como antes, por stdio)

```bash
python -m venv .venv && .venv/bin/pip install -e .
```

Con `.env` completo y `MCP_TRANSPORT=stdio`, el comando del servidor es
`.venv/bin/inverso-mcp` (en Windows `.venv\Scripts\inverso-mcp.exe`). El equipo
debe estar en ZeroTier, como en la versión anterior (ver [ACCESO.md](ACCESO.md)).

## Tests

```bash
pip install -e ".[dev]" && pytest
```

## Seguridad

- `.env` y `deploy/.env` contienen secretos: están en `.gitignore`, no los subas.
- En modo `admin` el token da control total sobre la base de producción
  (`db_owner`): guárdalo como una contraseña y cámbialo si se filtra. Si alguna
  vez quieres compartir el conector con otra persona, levanta para ella una
  instancia aparte en `readonly`.
- En modo `readonly` la validación de SQL es una capa adicional; lo ideal es usar
  una cuenta con solo `db_datareader`.
- `fix_articulo_4701.py` no se migró como script: ese tipo de corrección ahora se
  hace con `execute_sql` (simular → revisar → `confirmar=true`).
