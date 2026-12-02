"""Preflight a complete conditional request without reserving or dispatching it."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256

from contractedge.model.admission import RequestQuote, context_fits


@dataclass(frozen=True)
class ConditionalCapacity:
    body_sha256: str
    wire_bytes: int
    wire_limit_bytes: int
    input_token_bound: int
    output_token_reserve: int
    context_token_limit: int
    money_input_token_bound: int
    fee_reserve_micro_cny: int
    fee_limit_micro_cny: int
    remaining_authorization_micro_cny: int
    rejections: tuple[str, ...]


def preflight(
    quote: RequestQuote, *, wire_limit_bytes: int, context_limit: int,
    fee_limit_micro_cny: int, remaining_authorization_micro_cny: int,
    input_cny_per_million: str, output_cny_per_million: str,
) -> ConditionalCapacity:
    """Measure the final wire body and enforce the registered limits separately.

    Context uses the configured tokenizer quote plus the full output reservation.
    Monetary bounds mirror the audited OpenAI-compatible transport, which
    reserves serialized UTF-8 bytes plus 1024 for input. Neither is observed usage.
    """
    if quote.prepared is None:
        raise ValueError('Conditional capacity requires a prepared transport request')
    body = quote.prepared.body
    wire_bytes = len(body)
    money_input_tokens = wire_bytes + 1024
    cost = (Decimal(input_cny_per_million) * money_input_tokens
            + Decimal(output_cny_per_million) * quote.output_tokens)
    fee_reserve = int(cost.to_integral_value(rounding=ROUND_CEILING))
    rejections = []
    if wire_bytes > wire_limit_bytes:
        rejections.append('WIRE_BYTE_LIMIT')
    if not context_fits(quote, context_limit, context_limit):
        rejections.append('CONTEXT_LIMIT')
    if fee_reserve > fee_limit_micro_cny:
        rejections.append('RUN_FEE_LIMIT')
    if fee_reserve > remaining_authorization_micro_cny:
        rejections.append('REMAINING_AUTHORIZATION')
    return ConditionalCapacity(
        body_sha256=sha256(body).hexdigest(), wire_bytes=wire_bytes,
        wire_limit_bytes=wire_limit_bytes, input_token_bound=quote.input_tokens,
        output_token_reserve=quote.output_tokens, context_token_limit=context_limit,
        money_input_token_bound=money_input_tokens, fee_reserve_micro_cny=fee_reserve,
        fee_limit_micro_cny=fee_limit_micro_cny,
        remaining_authorization_micro_cny=remaining_authorization_micro_cny,
        rejections=tuple(rejections),
    )
