"""续单裁定：按当前目录判定原回执试片的可领状态，并决定直接备料还是待确认。"""
from dataclasses import dataclass, field
from ..domain import InputError
from ..firing_match.restrictions import allowed, extra_gate
from ..firing_match.contracts import HoldIndex
from ..tile_trial.outcome import FiringSlip
from ..tile_trial.contracts import Instruction


# 停用原因码：记录已不在当前生效目录 / 被停用规则（hold）拦截 / 试片本身核验不过。
WITHDRAWN_RECORD = 'record-withdrawn'
WITHDRAWN_HOLD = 'tile-under-hold'


@dataclass(frozen=True)
class RenewalView:
    preferred: str
    available: tuple
    uncollectable: dict = field(default_factory=dict)
    gate_denials: dict = field(default_factory=dict)


def _trial_slip(query, record):
    """复刻试片核验；失败返回原因，由调用方归入不可领。"""
    try:
        tile = FiringSlip.after_inspection(record)
    except InputError:
        return None, 'trial-card-incomplete'
    clay = query.firing_brief.get('clay', '')
    finish = query.firing_brief.get('finish', '')
    age = int(query.firing_brief.get('max_trial_age', 2592000))
    if clay and clay not in tile.clay or finish and tile.appearance != finish:
        return None, 'incompatible-test-tile'
    if not 0 <= query.at - tile.tested <= age:
        return None, 'trial-outside-age-window'
    safe = record.recipe_data.get('range')
    target = query.firing_brief.get('range')
    if safe is not None and target is not None and (safe[0] > target[0] or safe[1] < target[1]):
        return None, 'trial-cannot-cover-target-range'
    return tile, ''


def build_view(query, prior, source, frame):
    """根据当前发布目录重算原回执每一批试片的可领状态。"""
    requested = [item['id'] for item in prior.get('items', ())]
    if not requested:
        raise InputError('original receipt issued no test tiles; nothing to renew')
    preferred = requested[0]
    catalogue = {record.key: record for record in source.records}
    holds = HoldIndex.parse(frame.data.get('holds', ()))
    gate_config = frame.data.get('config', {})

    available = []
    uncollectable = {}
    gate_denials = {}
    for key in requested:
        record = catalogue.get(key)
        if record is None:
            # 目录停用规则更新后该记录已不生效，失效试片不得进入新签回执。
            uncollectable[key] = WITHDRAWN_RECORD
            continue
        if holds.blocked(record, query):
            uncollectable[key] = WITHDRAWN_HOLD
            continue
        gate_reason = extra_gate(query.firing_brief, record.recipe_data)
        if gate_reason:
            uncollectable[key] = gate_reason
            gate_denials[key] = gate_reason
            continue
        try:
            admission = allowed(record, query, gate_config)
        except InputError:
            uncollectable[key] = 'invalid-operational-metadata'
            continue
        if not admission.allowed:
            reason = admission.diagnostics[0] if admission.diagnostics else 'tile-not-admitted'
            uncollectable[key] = reason
            gate_denials[key] = reason
            continue
        slip, slip_failure = _trial_slip(query, record)
        if slip is None:
            uncollectable[key] = slip_failure
            continue
        available.append((key, record, slip))

    return RenewalView(preferred, tuple(available), uncollectable, gate_denials)


def adjudicate(view):
    """返回续单指令：可直接备料则签发，否则转人工待确认。"""
    collectable = [key for key, _, _ in view.available]

    # 首选仍可领：直接签首选那一批。
    if view.preferred in collectable:
        return _instruction_for(view.preferred, view, 'renew-preferred-tile')

    # 首选已停用：原单只推荐一批且现在还可领（即唯一备选）时，续单直接签那一批。
    if len(collectable) == 1:
        return _instruction_for(collectable[0], view, 'renew-only-available-tile')

    # 没有可领试片：转人工，安排新试片。
    if not collectable:
        return Instruction.manual(
            'fire-a-new-test-tile',
            blocks=sorted(set(view.uncollectable.values())),
            unavailable=list(view.uncollectable))

    # 多个备选且师傅未补明代号：为免发错釉，待人工确认。
    return Instruction.manual(
        'await-glaze-code-confirmation',
        candidates=collectable,
        unavailable=list(view.uncollectable))


def _instruction_for(key, view, reason):
    chosen = next(((record, slip) for ident, record, slip in view.available if ident == key), None)
    if chosen is None:  # pragma: no cover - 防御性分支
        raise InputError('renewal selection is not collectable')
    record, slip = chosen
    item = {'id': record.key, 'tile': slip.tile, 'batch': slip.batch,
            'finish': slip.appearance, 'thermal_headroom': None,
            'firing_range': record.recipe_data.get('range'), 'trial_at': slip.tested}
    return Instruction('renew-test-tile', (item,), ('compare-dry-and-fired-color',),
                       details={'renewal_reason': reason, 'preferred': view.preferred,
                                'unavailable': list(view.uncollectable)})
