"""Configuracion central. Todo sale de variables de entorno (.env); nunca hay claves en el codigo."""
import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")


def cfg(nombre, defecto=""):
    return os.getenv(nombre, defecto)


def cfg_int(nombre, defecto=0):
    try:
        return int(os.getenv(nombre, defecto))
    except (TypeError, ValueError):
        return defecto
