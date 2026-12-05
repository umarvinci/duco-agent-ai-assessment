"""Unit tests: vision output mapping/verification and the OpenAI adapter (fake client)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import httpx2 as httpx  # transport library used by openai>=3
import openai
import pytest

from duco_agent.config.settings import ConfigurationError, RunMode, Settings
from duco_agent.extraction.vision import (
    CONTRADICTED,
    UNVERIFIABLE,
    VERIFIED,
    VField,
    VisionBilling,
    VLine,
    billing_from_vision,
)
from duco_agent.providers.base import ImageInput, ModelResponseError, ModelUnavailableError
from duco_agent.providers.openai_provider import OpenAIVisionModel
from duco_agent.schemas.evidence import ExtractionMethod

LIVE = Settings(
    mode=RunMode.LIVE,
    openai_api_key="sk-test-not-real",
    vision_model="configured-vision-model",
    allow_external_transmission=True,
)


def vision_bill(total_quote: str = "Total Charges: INR 30,000.00") -> VisionBilling:
    none = VField(value=None, quote=None)
    return VisionBilling(
        document_kind="invoice",
        patient_name=VField(value="Priya Sen", quote="Patient Name: Priya Sen"),
        provider_name=none,
        document_number=none,
        document_date=VField(value="28-Nov-2026", quote="Invoice Date: 28-Nov-2026"),
        stated_diagnosis=none,
        line_items=[
            VLine(
                description="Physical therapy evaluation",
                service_dates="05-Oct-2026",
                quantity="1",
                unit_rate="3,000.00",
                amount="30,000.00",
                printed_code=None,
                quote="05-Oct-2026 Physical therapy evaluation 1 3,000.00 30,000.00",
            ),
            VLine(
                description="bad amount",
                service_dates=None,
                quantity=None,
                unit_rate=None,
                amount="about thirty",
                printed_code=None,
                quote="x",
            ),
        ],
        total=VField(value="30,000.00", quote=total_quote),
        amount_paid=none,
        balance_due=none,
        payment_status=VField(value="unpaid", quote="Payment Status: UNPAID"),
        suspicious_instructions=[],
    )


def test_vision_values_verified_against_local_text() -> None:
    verify = "Patient Name: Priya Sen\nTotal Charges: INR 30,000.00\nPayment Status: UNPAID"
    doc = billing_from_vision(vision_bill(), "d", verify)
    assert doc.total.value == Decimal("30000.00")
    assert doc.total.confidence == VERIFIED
    assert doc.total.evidence[0].method is ExtractionMethod.VISION_LLM
    assert doc.payment_status.value == "UNPAID"
    assert len(doc.line_items) == 1  # unparseable amount dropped, never guessed
    assert doc.line_items[0].amount.confidence == CONTRADICTED  # quote not in local text


def test_vision_without_local_text_is_unverifiable() -> None:
    doc = billing_from_vision(vision_bill(), "d", None)
    assert doc.total.confidence == UNVERIFIABLE


class FakeResponses:
    def __init__(self, result=None, error: Exception | None = None):
        self.result, self.error, self.kwargs = result, error, None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.result


def model_with(responses: FakeResponses) -> OpenAIVisionModel:
    return OpenAIVisionModel(LIVE, client=SimpleNamespace(responses=responses))


def test_openai_adapter_sends_images_and_uses_configured_model() -> None:
    parsed = vision_bill()
    responses = FakeResponses(
        SimpleNamespace(
            output_parsed=parsed, usage=SimpleNamespace(input_tokens=1200, output_tokens=300)
        )
    )
    result, usage = model_with(responses).extract(
        instructions="extract", images=[ImageInput(b"\x89PNG", "image/png")], schema=VisionBilling
    )
    assert result is parsed
    assert (usage.model, usage.input_tokens, usage.output_tokens) == (
        "configured-vision-model",
        1200,
        300,
    )
    content = responses.kwargs["input"][0]["content"]
    assert content[0]["image_url"].startswith("data:image/png;base64,")
    assert responses.kwargs["text_format"] is VisionBilling


def test_openai_adapter_missing_parse_is_response_error() -> None:
    responses = FakeResponses(SimpleNamespace(output_parsed=None, usage=None))
    with pytest.raises(ModelResponseError):
        model_with(responses).extract(instructions="x", images=[], schema=VisionBilling)


_REQUEST = httpx.Request("POST", "https://example.invalid/v1/responses")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (openai.APITimeoutError(request=_REQUEST), ModelUnavailableError),
        (openai.APIConnectionError(request=_REQUEST), ModelUnavailableError),
        (
            openai.BadRequestError(
                "bad", response=httpx.Response(400, request=_REQUEST), body=None
            ),
            ModelResponseError,
        ),
        (ValueError("schema validation failed"), ModelResponseError),
    ],
)
def test_openai_adapter_maps_errors(error: Exception, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        model_with(FakeResponses(error=error)).extract(
            instructions="x", images=[], schema=VisionBilling
        )


def test_openai_adapter_requires_configured_model() -> None:
    with pytest.raises(ConfigurationError):
        OpenAIVisionModel(Settings(), client=object())
