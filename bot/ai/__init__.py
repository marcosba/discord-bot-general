"""Subsistema de IA intercambiable (ver ARCHITECTURE.md §4)."""
from .chain import ProviderChain
from .provider import ChatMessage, ChatRequest, ModelCapabilities
from .service import AIService

__all__ = ["ProviderChain", "AIService", "ChatMessage", "ChatRequest",
           "ModelCapabilities"]
