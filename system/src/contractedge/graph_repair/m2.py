"""M2 draft skeleton: local retrieval, summarizer role, compiled checks, repeated-read dedupe.

Every entry point is a pure function of (variant, input). When the variant has no active M2 switch, each function
returns its input object unchanged, so the content the model sees is byte-identical to the baseline. Behaviour for
active switches is only stubbed here: observations are appended (never rewritten) with an `[ce-m2]` note that keeps
the original text and handles, matching the M2 plan (summaries are new observations; originals stay addressable).
"""
from __future__ import annotations

NOTE = '[ce-m2]'


def active(variant) -> bool:
    return bool(getattr(variant, 'm2_active', False))


def prompt_section(variant) -> str:
    """Method note for the instance template; empty when M2 abstains."""
    if not active(variant):
        return ''
    parts = ['## Local retrieval notes', '']
    line = ('The executor may append `[ce-m2]` notes to command outputs: program-located consumers of the values or '
            'symbols you read')
    if variant.m2_summarizer != 'off':
        line += ', and a cited summary of that material (the original lines stay in the output above the note)'
    if variant.m2_checks:
        line += ', and the result of compiled relational checks on the rendered output'
    parts.append(line + '. Treat notes as leads; the public check is unchanged.')
    return '\n'.join(parts + ['', ''])


def augment_observation(variant, observation: str, notes=()) -> str:
    """Append notes after the original observation; identity when M2 abstains or there is nothing to add."""
    if not active(variant) or not notes:
        return observation
    return observation + '\n' + '\n'.join(f'{NOTE} {n}' for n in notes)


def dedupe_key(variant, command: str, output: str):
    """Key for repeated-read dedupe; None (never dedupe) unless m2_dedupe is on."""
    if not getattr(variant, 'm2_dedupe', False):
        return None
    import hashlib
    return hashlib.sha256(command.encode() + b'\0' + output.encode()).hexdigest()
