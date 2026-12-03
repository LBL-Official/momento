from __future__ import annotations


def register(reg) -> None:
    from .model import M4Model
    reg.add_model(M4Model())
