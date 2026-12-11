"""Cliente de Gemini. La clave se lee SIEMPRE de la variable de entorno GEMINI_API_KEY (.env)."""
import time

from app.config import cfg


class ErrorLLM(Exception):
    pass


def modelos():
    lista = [m.strip() for m in cfg("GEMINI_MODELS", "gemini-3.5-flash-lite,gemini-3.8-flash").split(",") if m.strip()]
    return lista or ["gemini-3.5-flash-lite"]


def generar(prompt, sistema=None):
    """Devuelve (texto, modelo_usado). Si un modelo esta saturado (503/429) o retirado (404) pasa al siguiente."""
    clave = cfg("GEMINI_API_KEY")
    if not clave:
        raise ErrorLLM("Falta GEMINI_API_KEY. Copia .env.example a .env y pega tu clave (https://aistudio.google.com/apikey).")
    from google import genai
    from google.genai import types
    cliente = genai.Client(api_key=clave)
    ultimo = None
    for m in modelos():
        for intento in range(3):
            try:
                r = cliente.models.generate_content(
                    model=m, contents=prompt,
                    config=types.GenerateContentConfig(system_instruction=sistema, temperature=0.1))
                if r.text:
                    return r.text, m
                ultimo = "respuesta vacia"
                break
            except Exception as e:  # noqa: BLE001
                ultimo = str(e)
                if any(x in ultimo for x in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                    time.sleep(2 * (intento + 1))
                    continue
                break
    raise ErrorLLM("Gemini no respondio con ninguno de los modelos %s. Ultimo error: %s" % (modelos(), (ultimo or "")[:200]))
