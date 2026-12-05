# Experimental post-edit public bridge guidance

The optional profile field is `"post_edit_public_bridge_hint": "public-bridge-post-edit-v1"`.
Its default is absent. The loader requires a full research profile, an existing
published bridge, and an unregistered M4 check when the field is provided.

After an edit produces the normal unregistered-check abstention, the tool
observation reminds the model of the existing standalone `ce-public` command
and limits its interpretation to the published scenario. If there is no next
request, the model does not receive that observation. The change adds text
to the serialized request and can affect context use. Invoking the bridge
consumes the existing budget and uses the existing isolation, timeout, and
receipt checks.

This option does not automate bridge execution or enable a new check. The
default release comparison and existing research methods retain their
original behavior. A paid comparison requires a separately qualified
research-versus-research release entry, frozen inputs and new authorization.

## Ordered preparation

Use `release/prepare_round.py` with a two-unit selection and
`"mode": "public-bridge-hint-pair"`. Each unit selects one case whose
research profile has an existing published bridge and no registered M4.
Give each unit both research roles in its declared `arm_order` and seed
the existing selector to produce that order.

```sh
PYTHONPATH=system/src python system/release/prepare_round.py \
  --selection /private/SELECTION.json --output /private/new-round \
  --root /private/public-assets --admin /private/scoring-registration
```

The preparer writes a round digest, independent role profiles and run IDs,
the no-transport receipts, and an authorization request. The CONTROL role
keeps the original observation. TREATMENT adds only the reminder.
The mode uses the ordinary ordered predecessor, resource, budget, and
one-shot scoring gates. Without a separately approved round and unit lock,
the preparation artifacts grant no dispatch or scoring.
