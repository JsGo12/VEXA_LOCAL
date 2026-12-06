# VEXA en Docker

Alternativa al servidor Windows de [despliegue.md](despliegue.md). Archivos, todos en `Codigo/docker/`: `Dockerfile`, `docker-compose.yml`, `Dockerfile.dockerignore` (exclusiones de la imagen; requiere BuildKit, activo por defecto en Docker Desktop), `.env.docker.example` e `iniciar.ps1` (primera puesta en marcha). El contexto de construcción es `Codigo/`.

## Diseño (por qué así)

```text
┌──────────── red del contenedor «tailscale» (compartida) ────────────┐
│  tailscale  →  interfaz tailscale0 con IP 100.x (nodo «vexa-servidor») │
│  vexa       →  escucha en 127.0.0.1:5000 y 100.x:5000                  │
│  ollama     →  escucha SOLO en 127.0.0.1:11434                         │
└──────────────────────────────────────────────────────────────────────┘
        sin «ports:»: nada se publica en la red local del equipo
```

- Se mantiene la política de red de VEXA: `VEXA_HOST` y `OLLAMA_HOST` siguen siendo loopback y el segundo listener es solo la IP de Tailscale. **No se usa `0.0.0.0` ni se publican puertos.**
- VEXA no tiene la CLI de Tailscale: detecta la IP en la interfaz `tailscale0` (solo interfaces llamadas `tailscale…`, para no confundirla con una IP CGNAT del proveedor).
- La imagen de Ollama escucha en `0.0.0.0` por defecto; el compose lo fuerza a `127.0.0.1` para que no quede expuesto en Tailscale.
- La imagen no lleva `.env`, datos, pruebas ni entornos locales (`docker/Dockerfile.dockerignore`). Corre con un usuario sin privilegios.

## ⚠️ Diferencias de seguridad con el servidor Windows

1. **Sin DPAPI.** En Linux no existe DPAPI: `vault.key` y `web_secret.key` quedan en el volumen `vexa_datos` con permisos `600`, sin la protección de la cuenta de Windows. Quien tenga acceso al Docker del equipo puede leer la clave. Protege el equipo y los respaldos del volumen.
2. **Los datos de Windows no se pueden reutilizar.** La `vault.key` de `%USERPROFILE%\.vexa_local` está cifrada con DPAPI y la base guarda rutas de Windows. **No montes esa carpeta en el contenedor.** El contenedor empieza con una base vacía y su propio administrador.
3. Es otro nodo de Tailscale (`vexa-servidor`) con su propia IP 100.x: los PCs de abogados deben apuntar a esa IP, no a la del PC anfitrión.

## Uso

Requisitos: Docker Desktop (backend WSL 2, Compose 2.24 o superior) en el PC servidor.

### Con el script (recomendado)

```powershell
Set-Location docker      # desde la carpeta Codigo
powershell -ExecutionPolicy Bypass -File .\iniciar.ps1                 # modelo de chat llama3.2:1b
powershell -ExecutionPolicy Bypass -File .\iniciar.ps1 -Modelo llama3.2   # u otro modelo
```

`iniciar.ps1` hace los pasos de abajo en orden: revisa Docker Desktop (si falta, ofrece instalarlo con winget; si está cerrado, lo abre), crea `.env.docker` si no existe, levanta Tailscale y abre en el navegador el enlace de inicio de sesión, espera la IP 100.x, construye y levanta VEXA y Ollama, descarga los modelos que falten (`-SinModelos` lo omite), espera a que VEXA responda, muestra la contraseña inicial (y borra el archivo cuando confirmas que la anotaste) y termina con la dirección de acceso. Se puede volver a ejecutar sin riesgo: no repite lo que ya está hecho.

### A mano

```powershell
Set-Location docker      # desde la carpeta Codigo; todos los comandos docker compose, desde aquí
Copy-Item .env.docker.example .env.docker      # opcional: modelo, MagicDNS…
docker compose up -d --build
docker compose logs -f tailscale               # 1.ª vez: abre el enlace "To authenticate, visit…"
docker compose exec tailscale tailscale ip -4  # IP 100.x para los clientes
docker compose exec ollama ollama pull llama3.2:1b
docker compose exec ollama ollama pull bge-m3
docker compose exec vexa cat /data/vexa/credenciales_admin_inicial.txt   # contraseña inicial del admin
docker compose exec vexa rm /data/vexa/credenciales_admin_inicial.txt    # bórrala después de anotarla
```

VEXA espera a que Tailscale tenga IP (hasta unos 10 minutos). Si iniciar sesión en Tailscale tomó más que eso, `docker compose up -d` falla con "dependency failed to start": vuelve a ejecutarlo.

Abre `http://<IP 100.x>:5000` desde un dispositivo de tu tailnet (el PC anfitrión también, si está en Tailscale). En los PCs de abogados: `configurar-cliente.ps1 -Url http://<IP 100.x>:5000`.

**Clave de Tailscale (opcional):** en lugar del enlace interactivo puedes ejecutar `$env:TS_AUTHKEY='tskey-…'; docker compose up -d` **solo la primera vez**. El estado queda en el volumen `tailscale_estado`; no guardes la clave en archivos.

## Operación

| Tarea | Comando |
|---|---|
| Estado | `docker compose ps` (VEXA y Tailscale tienen healthcheck) |
| Logs | `docker compose logs -f vexa` |
| Actualizar código | `docker compose up -d --build vexa` (las migraciones respaldan la base antes) |
| Detener | `docker compose down` (los volúmenes se conservan; **nunca** uses `down -v`). VEXA se cierra limpio con la señal de Docker. |

## Volúmenes

| Volumen | Ruta en el contenedor | Contenido |
|---|---|---|
| `vexa_datos` | `/data` (VEXA usa `/data/vexa`) | Base, documentos cifrados, `vault.key`, `web_secret.key` |
| `vexa_respaldos` | `/respaldos` | Respaldos automáticos cifrados (`vexa-*.vexabackup`) |
| `ollama_modelos` | `/root/.ollama` | Modelos de Ollama |
| `tailscale_estado` | `/var/lib/tailscale` | Identidad del nodo Tailscale |

## Respaldos

El servidor crea un respaldo cifrado cada 24 h en el volumen `vexa_respaldos` y conserva los últimos 7 (se ve y se puede forzar en **Administración > Respaldos**; cambia la frecuencia con `VEXA_BACKUP_HOURS`/`VEXA_BACKUP_KEEP` en `.env.docker`). Ese volumen está en el mismo equipo: **copia los respaldos fuera** con regularidad, a un disco externo y nunca a OneDrive/Drive:

```powershell
docker compose cp vexa:/respaldos E:\RespaldosVEXA
```

**Clave de recuperación (hazlo una vez).** En Linux los respaldos solo se pueden abrir con la clave del vault; si se pierde el volumen `vexa_datos`, sin esta clave no se recupera nada:

```powershell
docker compose exec vexa python backend/scripts/clave_recuperacion.py /respaldos/vexa-clave.vexakey
docker compose cp vexa:/respaldos/vexa-clave.vexakey E:\
docker compose exec vexa rm /respaldos/vexa-clave.vexakey    # no la dejes junto a los respaldos
```

Guarda la contraseña en un lugar distinto del archivo.

**Restaurar** (con VEXA detenido; los datos actuales quedan al lado como `/data/vexa.before-restore-…`):

```powershell
docker compose stop vexa
docker compose run --rm --no-deps vexa python backend/scripts/backup_vexa.py restore /respaldos/vexa-AAAAMMDD-HHMMSS.vexabackup --replace
docker compose start vexa
```

En otro equipo (volumen `vexa_datos` nuevo), copia primero el respaldo y la clave al contenedor con `docker compose cp E:\… vexa:/respaldos/` y agrega `--clave-recuperacion /respaldos/vexa-clave.vexakey` al comando de restaurar.

## Limitaciones verificadas

Sin Docker en el equipo de desarrollo, la imagen todavía no se ha construido. Lo verificado sin Docker: todas las dependencias tienen paquetes binarios para Linux con Python 3.14 (no hace falta compilador en la imagen `slim`), y las pruebas comprueban que la configuración del contenedor es válida para VEXA (loopback, Tailscale, `/data/vexa` y `/respaldos`). La primera vez, ejecuta `docker compose up -d --build` y revisa `docker compose logs vexa`.
