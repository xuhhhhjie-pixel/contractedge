"""Device-based free capacity accounting for Live and scoring."""

FIELDS = ('bytes', 'inodes')


def plan(live_required_free, sealed_retained, score_required_free, score_start_margin=None):
    margin = {} if score_start_margin is None else score_start_margin
    parts = (live_required_free, sealed_retained, score_required_free, margin)
    for phase in parts:
        for device, resource in phase.items():
            if (not isinstance(device, str) or not device or set(resource) != set(FIELDS)
                    or any(type(resource[key]) is not int or resource[key] < 0 for key in FIELDS)):
                raise ValueError('Use explicit device identifiers and nonnegative integer bytes and inodes')
    if margin.keys() - score_required_free.keys():
        raise ValueError('A scoring margin needs a score floor on the same device')
    empty = dict.fromkeys(FIELDS, 0)
    result = {}
    for device in sorted(set().union(*parts)):
        live, retained, score, extra = (phase.get(device, empty) for phase in parts)
        score_start = {k: score[k] + extra[k] for k in FIELDS}
        scoring_peak = {k: retained[k] + score_start[k] for k in FIELDS}
        result[device] = {
            'live_phase_minimum': live,
            'retained_after_seal': retained,
            'score_phase_floor_after_seal': score,
            'score_start_margin': extra,
            'score_phase_minimum_after_seal_with_margin': score_start,
            'score_phase_against_pre_live_free': scoring_peak,
            'minimum_at_live_start': {k: max(live[k], scoring_peak[k]) for k in FIELDS},
        }
    return result
