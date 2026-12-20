"""A minimal, synthetic-only projection to ProactiveAgent's timestamped eval input.

Never import its evaluator (constructs a network client at import). Model action is
separate from execution, and absent data is not interpreted as a successful wait.
"""
from dataclasses import dataclass, asdict
from .minicpm import Suggestion


@dataclass(frozen=True)
class ReviewRecord:
    event_id: str
    outcome: str
    proposed: str | None
    final: str
    reason: str
    simulated: bool = True

    def as_dict(self):
        return asdict(self)


def intervention_allowed(event_id, proposal, *, status="valid", denied_by=None):
    """Pure audit of the gate. No model call or side effects."""
    if status != "valid":
        return ReviewRecord(event_id,status,None,"silent",status)
    if not isinstance(proposal,Suggestion) or proposal.event_id!=event_id:
        return ReviewRecord(event_id,"invalid_response",None,"silent","invalid_response")
    if denied_by:
        return ReviewRecord(event_id,"local_veto",proposal.action,"silent",denied_by)
    if proposal.action=="wait":
        return ReviewRecord(event_id,"model_wait","wait","silent","model_wait")
    return ReviewRecord(event_id,"proposed",proposal.action,proposal.action,"model_proposal")


def projection(entry, audit=None):
    """Time/Event and agent_response stay distinct from the local policy decision."""
    obs=entry.observation
    if obs.source not in ("replay","board_sim"):
        raise PermissionError("只允许模拟事件导出")
    if audit and audit.event_id!=obs.event_id:
        raise ValueError("复核与事件不匹配")
    # The original evaluator maps 'Proactive Task' = null to an empty response list.
    # Missing response (timeout, no invocation) must instead remain unknown.
    answer=None
    if audit and audit.proposed:
        answer=[] if audit.proposed=="wait" else [audit.proposed]
    return {
        "observation":{"time":obs.at,"event":obs.kind},
        "agent_response":answer,
        "simulated":True,
        "review":audit.as_dict() if audit else None,
        "local":{"action":entry.decision.action,"reason":entry.decision.reason},
    }
