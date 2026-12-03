from __future__ import annotations


def register(reg) -> None:
    from .model import M3Model
    reg.add_model(M3Model())
