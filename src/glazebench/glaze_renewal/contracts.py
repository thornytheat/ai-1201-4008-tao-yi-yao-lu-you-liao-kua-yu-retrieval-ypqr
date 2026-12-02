"""续试烧单的数据契约与请求归一。"""
from ..domain import GlazeBrief, InputError, make_query, object_value, wording


def renewal_envelope(raw):
    envelope = object_value(raw, 'request')
    origin = wording(envelope.get('receipt', ''), 'receipt', 120)
    if not origin:
        raise InputError('renewal requires the original receipt token')
    normalized = dict(envelope)
    normalized.setdefault('text', '')
    return origin, normalized


def renewal_query(normalized, actor, now):
    # 续单不再做文本召回，关键词留空；窑温、泥料等执行约束仍按本次请求校验。
    brief = make_query(normalized, actor, now, glaze_keywords=(), context_transform=dict)
    return GlazeBrief(brief.actor, brief.text, (), brief.at, brief.limit, brief.firing_brief,
                      brief.glaze_notices, brief.session, brief.turn)
