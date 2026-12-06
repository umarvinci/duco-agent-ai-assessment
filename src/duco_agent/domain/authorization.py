"""Pre-authorisation rules from synthetic policy terms (no approval decisions are made)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from duco_agent.domain.claims import Claim, ClaimStatus
from duco_agent.domain.policy import PolicyTerms


class AuthorizationRule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str | None
    required: bool
    retrospective: bool  # completed services: reimbursement, not prospective authorisation
    clause_id: str
    documents: tuple[str, ...]
    note: str


def authorization_rules(policy: PolicyTerms, claim: Claim) -> list[AuthorizationRule]:
    """One rule per claim line code. Completed care is never treated as a prospective
    pre-authorisation request (it is reimbursement under the policy's documentation list).
    """
    out = []
    for code in dict.fromkeys(line.code for line in claim.lines):
        if claim.status is ClaimStatus.ACTUAL:
            out.append(
                AuthorizationRule(
                    code=code,
                    required=False,
                    retrospective=True,
                    clause_id=policy.clauses.preauthorization,
                    documents=policy.reimbursement_documents,
                    note="Completed services: submit for reimbursement with supporting documents.",
                )
            )
            continue
        required = code is not None and code in policy.preauth_required_codes
        out.append(
            AuthorizationRule(
                code=code,
                required=required,
                retrospective=False,
                clause_id=policy.clauses.preauthorization,
                documents=policy.preauth_documents if required else (),
                note=(
                    "Pre-authorisation required before the planned procedure; approval is not "
                    "guaranteed."
                    if required
                    else "No pre-authorisation requirement configured for this code."
                ),
            )
        )
    return out
