# MEMORIA

Aplicacion local para importar tus conversaciones y notas, extraer mensajes, detectar temas, construir una cronologia y verificar cada acontecimiento. Todo el procesamiento ocurre en tu equipo.

## Caracteristicas

- Importa JSON de ChatGPT y Claude, exportaciones de WhatsApp (TXT/ZIP), notas EML/MBOX/TXT.
- Evita duplicados por huella SHA-256.
- Biblioteca documental con busqueda y eliminacion por archivo.
- Analisis por palabras clave y descubrimiento de vocabulario propio.
- Cronologia y verificacion de acontecimientos.
- Centro de IA opcional con Ollama (un modelo y una tarea a la vez).

## Requisitos

- Python 3.10 o superior.
- Dependencias: `streamlit`, `pandas`, `psutil`, `tzdata`.
- Opcional: [Ollama](https://ollama.com) para el Centro de IA.

## Instalacion

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Uso

```bash
streamlit run app.py
```

O ejecuta el lanzador incluido:

```bash
python launcher.py
```

En el primer uso, configura tu nombre tal como aparece en WhatsApp y tus correos. Los originales se copian a `storage/originals/` y no se modifican.

## Privacidad

- La interfaz escucha solo en `localhost`.
- Los archivos, bases de datos y exportaciones se guardan en `storage/` y estan excluidos de git.
- No se envia informacion a ningun servidor; la IA, si se usa, corre en Ollama local.

## Pruebas

```bash
python -m unittest discover -s tests -t .
```

## Licencia

Propietaria. Consulta `LICENSE`.
