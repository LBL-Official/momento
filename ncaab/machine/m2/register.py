from __future__ import annotations


def register(reg) -> None:
    from .model import M2Model
    reg.add_model(M2Model())
