"""续单服务：装配续单回执，复用统一查询链路与试片核验规则。"""
from collections import Counter
from ..domain import InputError, fingerprint
from ..pigment_channels.service import index_identity
from ..tile_trial.outcome import checks_for, ops_check
from ..tile_trial.service import seal_receipt
from .contracts import renewal_envelope, renewal_query
from .adjudication import build_view, adjudicate


def renewal_identity(origin, query, recipe_revision):
    # 续单回执对同一原回执、同一操作者稳定，支撑隔班重试的幂等。
    audience = query.actor.key, tuple(sorted(query.actor.roles)), query.actor.operator
    return fingerprint(['renewal', origin, audience, recipe_revision.cursor])


def prepare_renewal(raw, actor, frame, now):
    origin, normalized = renewal_envelope(raw)
    query = renewal_query(normalized, actor, now)
    return origin, query


def finalize_renewal(origin, query, prior, source, frame):
    if frame.recipe_revision != source.recipe_revision:
        raise InputError('receipt cannot refer to a different release')
    view = build_view(query, prior, source, frame)
    assignment = adjudicate(view)
    operational = dict(operational_checks=checks_for(assignment),
                       shift_readiness=ops_check(query.firing_brief, assignment.items))
    exclusions = dict(Counter(view.uncollectable.values()))
    handoff = dict(cursor=frame.recipe_revision.cursor, generation=frame.recipe_revision.generation,
                   edition_digest=frame.recipe_revision.digest,
                   exclusions=exclusions,
                   retrieval={'index_digest': index_identity(source, source.records)},
                   ordering={'preferred': view.preferred, 'collectable': [k for k, _, _ in view.available]},
                   reason=assignment.checks[0] if assignment.status == 'manual-review'
                          else assignment.details['renewal_reason'],
                   source_quarantine_count=len(source.trial_notices),
                   origin_receipt=origin)
    handoff['notes'] = query.glaze_notices
    payload = dict(status=assignment.status, items=assignment.items, checks=assignment.checks,
                   details=assignment.details | {'uncollectable': dict(view.uncollectable)}) | operational | handoff
    request_id = renewal_identity(origin, query, frame.recipe_revision)
    return seal_receipt(payload, request_id), request_id
