# VEXA — repositorio de pruebas

Copia del proyecto [JsGo12/VEXA_LOCAL](https://github.com/JsGo12/VEXA_LOCAL) para probar cambios sin tocar
el repositorio principal. Usa solo documentos ficticios.

## Qué probar

| Qué | Cómo | Estado |
|---|---|---|
| Backend (pytest) | `cd Codigo` → `.\.venv\Scripts\python.exe -m pytest -q backend\tests` | 183 pasan, 1 omitida (OCR sin Tesseract) |
| Linter | `.\.venv\Scripts\python.exe -m ruff check backend` | Sin errores |
| Docker | `cd Codigo\docker` → `docker compose up -d --build`, luego `docker compose logs vexa` | **Sin probar**: falta un PC con Docker Desktop |
| Instalador | `powershell -ExecutionPolicy Bypass -File .\desktop\build.ps1` (en `Codigo`) | Sin probar en un Windows limpio |
| Chat: botón Detener | Preguntar en un caso y presionar Detener o Esc a mitad de la respuesta | Probado solo con pruebas automáticas |

Guía de Docker: [Codigo/docs/docker.md](Codigo/docs/docker.md).

## Cómo reportar

Anota qué hiciste, qué esperabas y qué pasó, con la salida o el log completo
(`docker compose logs vexa`, el error de pytest, etc.). No pegues contraseñas, claves ni el `.env`.
