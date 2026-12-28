"""Bruh - the agentic language.

Public API:
    from bruh import run_source, Interpreter
    interp = run_source('print("hello from bruh")')
"""

from .analysis import inspect_source
from .capabilities import default_registry
from .interpreter import BruhError, Interpreter, run_source, stringify
from .lexer import LexError, tokenize
from .parser import ParseError, parse

__version__ = "0.3"

__all__ = [
    "BruhError",
    "Interpreter",
    "LexError",
    "ParseError",
    "default_registry",
    "inspect_source",
    "parse",
    "run_source",
    "stringify",
    "tokenize",
]