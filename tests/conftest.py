import os
import pytest

# Entorno de pruebas del sandbox: ajustar a los puertos reales cuando se prueba contra Docker
os.environ.setdefault("MAX_REINTENTOS", "3")
