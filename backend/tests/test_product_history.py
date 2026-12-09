from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.controllers import workbench_controller as controller
from app.core.dealer_identity import dealer_identity


@pytest.mark.asyncio
async def test_product_history_uses_current_identity_when_organization_changed(monkeypatch):
    dealer = {"sector": "B2B", "distributor_code": "1", "sd": "new", "rsm": None,
              "distributor_status": 1}
    source = {"sector": "B2B", "distributor_code": "1", "sd": "old", "rsm": None,
              "dpf1": "A", "oil_level": None, "volume_2025": 4, "c3_2025": 1,
              "volume_2026": None, "c3_2026": None}
    service = SimpleNamespace(_scoped_budget=AsyncMock(return_value=SimpleNamespace(sector="B2B")))
    repo = SimpleNamespace(list_directory=AsyncMock(return_value=[dealer]),
                           list_product_history=AsyncMock(return_value=[source]))
    monkeypatch.setattr(controller, "_workspace_service", lambda *_: service)
    monkeypatch.setattr(controller, "ReferenceRepository", lambda *_: repo)
    response = await controller.get_product_history(
        1, object(), SimpleNamespace(dealer_sectors=("B2B",)),
    )
    assert response.data[0]["dealerId"] == dealer_identity(dealer)
    assert response.data[0]["volume_2025"] == 4.0


@pytest.mark.asyncio
async def test_product_history_rejects_ambiguous_codes(monkeypatch):
    common = {"sector": "PCMO", "distributor_code": "1", "rsm": None, "distributor_status": 1}
    service = SimpleNamespace(_scoped_budget=AsyncMock(return_value=SimpleNamespace(sector="PCMO")))
    repo = SimpleNamespace(list_directory=AsyncMock(return_value=[
        {**common, "sd": "A"}, {**common, "sd": "B"},
    ]))
    monkeypatch.setattr(controller, "_workspace_service", lambda *_: service)
    monkeypatch.setattr(controller, "ReferenceRepository", lambda *_: repo)
    with pytest.raises(HTTPException) as error:
        await controller.get_product_history(1, object(), SimpleNamespace(dealer_sectors=("PCMO",)))
    assert error.value.status_code == 409
