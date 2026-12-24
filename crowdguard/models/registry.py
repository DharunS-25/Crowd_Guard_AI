"""Small in-process registry for explicitly configured model adapters."""

from __future__ import annotations

from typing import Dict, Iterable, List

from crowdguard_contracts.evidence import ModelDescriptor

from .base import ModelAdapter


class ModelRegistry:
    def __init__(self, adapters: Iterable[ModelAdapter] = ()):
        self._adapters: Dict[str, ModelAdapter] = {}
        for adapter in adapters:
            descriptor = adapter.descriptor()
            if descriptor.ref in self._adapters:
                raise ValueError(f"duplicate model adapter: {descriptor.ref}")
            self._adapters[descriptor.ref] = adapter

    @property
    def adapters(self) -> List[ModelAdapter]:
        return list(self._adapters.values())

    def descriptors(self) -> List[ModelDescriptor]:
        return [adapter.descriptor() for adapter in self._adapters.values()]
