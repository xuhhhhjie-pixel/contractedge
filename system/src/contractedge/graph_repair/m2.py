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


LIVE_RESEARCH_ENVIRONMENT = (
    '## Execution environment\n\n'
    'Each Bash action starts in /testbed, the current candidate. Respect the public edit scope. '
    'The model Shell has no network access. Use the tools already present there; '
    'downloads and network-based installation will fail. The registered automatic '
    'Krusty/Helm check uses a separate container with its own pinned Helm and dependencies. '
    'Its Helm is not installed in the model Shell. The controller runs that check when '
    'the candidate changes. The standalone ce-public action runs the published public '
    'runner, which is a separate route and does not trigger that automatic check.\n\n'
)


def live_prompt_section(variant) -> str:
    """Describe the reserved controller action in the native Live protocol."""
    if not variant.m2_retrieval:
        return ''
    return (
        '## Local retrieval notes\n\n'
        'The controller handles ce-m2 as a read-only action, not as a Shell program. '
        'Put the entire action in your single Bash fence. Start its body with ce-m2 '
        'followed by a space and one JSON object. Do not wrap the JSON in Shell quotes '
        'or add cd, pipes, redirects, or other commands to this action.\n\n'
        '```bash\n'
        'ce-m2 {"op":"find","path":"example","symbol":"IllustrativeName"}\n'
        '```\n\n'
        'find locates Go types, functions, methods, variables, constants and direct struct fields, '
        'and Python classes, functions and methods. Use Type.Member for a Go field or method; '
        'a bare name can match several kinds or owners. Field results locate written declarations '
        'and offer field and owner reads; they do not establish promoted members, assignments or propagation. '
        'uses searches lexical references by symbol or literal text; hits can include '
        'comments and declarations. read takes a repository-relative file path and '
        'inclusive start/end lines and returns original text. Search only the relevant '
        'public scope. If ambiguous, narrow by path or owner. For a page boundary, '
        'pass the returned next or next_read object to ce-m2. For find, next pages verified hits '
        'and next_scan continues an incomplete scan. A partial scan or a source gap cannot establish uniqueness or absence. '
        'If the source changed, '
        'repeat the lookup on the new candidate. A repeat flag keeps the original text. '
        'Use ordinary Bash for other investigation and editing. Source observations '
        'describe the implementation; the public task defines required behavior.\n\n'
    )


REPAIR_PREFERENCE = (
    '## Follow-up reads\n\n'
    'Map returned start_line and end_line to the read parameters start and end. '
    'For a fictional returned location of example/sample.go at lines 4 through 8, use:\n\n'
    '```bash\n'
    'ce-m2 {"op":"read","path":"example/sample.go","start":4,"end":8}\n'
    '```\n\n'
    '## Source investigation and repair\n\n'
    "For source questions that fit M2's capabilities, prefer M2 to locate declarations "
    'or references and read the relevant original source. Use the returned locations and '
    'current-candidate identity to guide follow-up reads. Use ordinary Bash when M2 does '
    'not cover the needed operation, and for editing and permitted execution. Apply your own '
    'reasoned repair to the candidate source when you have sufficient evidence. Use actual '
    'build and public-check feedback to assess and revise the candidate. Do not treat '
    'retrieving source as completion of the repair task.\n\n'
)

INITIAL_RETRIEVAL_CALLS = 4
INITIAL_RETRIEVAL = (
    '## Initial source investigation\n\n'
    f'The initial investigation can use up to {INITIAL_RETRIEVAL_CALLS} model turns, '
    'within the same repair budget. Format errors, tool errors and misses also use a turn. '
    'Start from the public task and identify the source facts you need to answer. '
    'Use ce-m2 for declaration lookup, reference lookup and original source reads when suitable. '
    'Before a query, state one short factual question in your THOUGHT line. '
    'Choose follow-up queries using real prior results, and name specific evidence gaps when needed. '
    'Lexical references are leads; confirm their meaning from the source. '
    'A complete call graph is unnecessary. Ordinary Bash remains available for other investigation. '
    'If you have enough evidence to edit, start the THOUGHT line with "THOUGHT: EDIT" and '
    'give a normal single Bash edit action. This can end the phase early without using all its turns. '
    'After the phase ends, continue the original repair workflow in this conversation. '
    'The existing source history and ce-m2 remain available.\n\n'
)
INITIAL_RETRIEVAL_HANDOFF = (
    'The initial source investigation has ended. Continue the repair using the original workflow. '
    'Use the observations already in this conversation, and use ce-m2 again if a concrete question remains. '
    'The phase transition does not establish that the evidence is sufficient.'
)
