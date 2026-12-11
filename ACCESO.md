# Acceso a la base "inverso" (producción) — SQL Server

Réplica limpia de la base de Inverso, corriendo en la PC `GS_IEP`
(`GS_IEP\SQLEXPRESS`, base `inverso`). Las credenciales van en `.env`
(no lo subas a ningún repositorio). El usuario `sa` está **deshabilitado**.

Solo es alcanzable **vía ZeroTier** (red "Inverso_AI", id `AF415E486F8C2DAB`).
La IP de `GS_IEP` dentro de esa red es `192.168.193.176` (`SQLSERVER_HOST`).

## En la nube

La VM se une a la red con el contenedor `zerotier` de `deploy/docker-compose.yml`.
Solo hay que autorizar su nodo una vez en
[my.zerotier.com/network/AF415E486F8C2DAB](https://my.zerotier.com/network/AF415E486F8C2DAB)
(ver el paso 3 del README). La identidad del nodo se guarda en
`deploy/zerotier-data/`: si la borras, la VM aparece como un nodo nuevo y hay
que autorizarla otra vez.

## En un PC (modo local)

1. Instala ZeroTier: [zerotier.com/download](https://www.zerotier.com/download/).
2. Únete a la red: `zerotier-cli join AF415E486F8C2DAB`
3. Pide que autoricen tu equipo desde el panel (sin esto el tráfico sigue bloqueado).
4. Confirma con `zerotier-cli listnetworks`: la red debe estar en `OK`, no `ACCESS_DENIED`.

Prueba de red (PowerShell):

```powershell
Test-NetConnection 192.168.193.176 -Port 1433
```

`TcpTestSucceeded : True` indica que ZeroTier y el firewall están bien.
