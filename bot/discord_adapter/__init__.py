"""Adaptador a discord.py: SOLO este paquete importa la librería.

Traduce Discord → snapshots puros del núcleo y ejecuta las acciones
que el núcleo pide, re-verificando permisos/jerarquía (defensa en
profundidad). Si mañana se cambia discord.py por otra librería,
solo se reescribe este paquete.
"""
