"""Plantillas de prompts (cortas: en CPU leer el prompt también cuesta). Sube PROMPT_VERSION al cambiarlas."""
PROMPT_VERSION = "v2"

SYSTEM = ("Ayudas a una persona a reconstruir su historia a partir de sus propios mensajes. Reglas: solo lo que "
          "dice USUARIO es algo que la persona afirma; IA y OTRA PERSONA son contexto, nunca sus vivencias. No "
          "inventes. Las citas se copian EXACTAMENTE de un mensaje de USUARIO y se acompañan de su id. Responde "
          "SOLO con JSON válido, en español.")

EVENT = """Tema: {categoria}

Mensajes (cada uno con su id; <- CLAVE es el que contiene la coincidencia):
{bloques}

Responde SOLO con este JSON:
{{"tipo": "relato_propio|pregunta|hipotetico|cita_ajena|consejo_ia|otro",
 "resumen": "máximo 30 palabras, solo lo que afirma el USUARIO",
 "mensaje_id": id numérico del mensaje de USUARIO del que sacas la cita,
 "cita_literal": "fragmento copiado exactamente de ese mensaje",
 "es_declaracion_personal": true o false,
 "confianza": número de 0 a 1}}
Tipos: relato_propio = cuenta algo que vivió o vive; pregunta = pregunta o duda; hipotetico = ejemplo, deseo o \
suposición; cita_ajena = texto copiado de otra fuente; consejo_ia = repite lo que dijo la IA; otro = no encaja."""

PAIR = """Tema: {categoria}

Acontecimiento A (fechas: {fecha_a}):
{texto_a}

Acontecimiento B (fechas: {fecha_b}):
{texto_b}

Compara SOLO lo que afirma el USUARIO. Responde SOLO con este JSON:
{{"relacion": "contradice|repite|continua|sin_relacion",
 "razon": "una o dos frases",
 "mensaje_id_a": id de un mensaje de USUARIO de A, "cita_a": "copiada exactamente de ese mensaje",
 "mensaje_id_b": id de un mensaje de USUARIO de B, "cita_b": "copiada exactamente de ese mensaje"}}
contradice = afirmaciones incompatibles sobre el MISMO hecho (p. ej. fechas distintas); repite = el mismo hecho \
dicho otra vez de forma consistente; continua = B es una etapa posterior de A; sin_relacion = hechos distintos. \
No elijas cuál versión es la correcta. Si dudas, responde sin_relacion."""

VOCAB = """Palabra de partida: «{semilla}»
Palabra candidata: «{palabra}»

Ejemplos donde el usuario escribió la candidata:
{ejemplos}

¿Se usa con el mismo sentido que la palabra de partida (variante, jerga o apodo)? Responde SOLO con:
{{"veredicto": "si|probable|no|incierto",
 "significado": "qué parece significar en esos ejemplos, en pocas palabras",
 "mensaje_id": id del ejemplo que más lo muestra,
 "razon": "una frase"}}"""
