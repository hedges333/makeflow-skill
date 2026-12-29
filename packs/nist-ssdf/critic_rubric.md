# Target 40 Critic Rubric: NIST SSDF (SP 800-218 v1.1) Compliance Pack

Apply this public-domain checklist alongside Makeflow's Six Pillars Adversarial Review whenever `nist-ssdf` is active.
All normative checks anchor strictly on NIST SP 800-218 Version 1.1 Final (February 2022) practices (`PO`, `PS`, `PW`, `RV`).

## Normative NIST SP 800-218 v1.1 Verification Checklist

1. **Threat-Model Delta (`PW.1`, `PW.2`)**: Confirm design changes document external inputs, trust boundaries, authentication checks, and abuse paths (`SCAR-PACK-NIST-SSDF-0005`).
2. **Dependency Vetting and Pinning (`PW.4`, `PS.1`, `PS.3`)**: Verify GitHub Actions use 40-character SHAs and base images use `@sha256:` digests (`SCAR-PACK-NIST-SSDF-0006`). Confirm lockfiles exist and workflow tokens use least privilege (`SCAR-PACK-NIST-SSDF-0003`).
3. **Integrity and Installer Hygiene (`PW.4`, `PW.5`, `PO.5`)**: Reject `curl | sh` or `wget | sh` pipes and disabled TLS or signature flags (`SCAR-PACK-NIST-SSDF-0007`). Confirm build runners isolate ambient secrets (`SCAR-PACK-NIST-SSDF-0002`).
4. **Hardening and Secure Defaults (`PW.6`, `PW.9`, `PO.1`, `PO.3`)**: Confirm secure defaults and strict static checks (`SCAR-PACK-NIST-SSDF-0001`, `SCAR-PACK-NIST-SSDF-0008`). Verify release provenance or SBOM receipts when enabled (`SCAR-PACK-NIST-SSDF-0004`).
5. **Security Testing and Regressions (`PW.8`, `RV.1`, `RV.2`, `RV.3`)**: Confirm negative boundary tests assert exact denial reasons (`SCAR-PACK-NIST-SSDF-0010`). Verify `SECURITY.md` exists and vulnerability fixes include root-cause regression tests (`SCAR-PACK-NIST-SSDF-0011`, `SCAR-PACK-NIST-SSDF-0012`).
6. **Waiver Auditability (`PW.7`, `PO.1`)**: Verify strict-mode waivers record a human approver, rationale, and valid expiry (`SCAR-PACK-NIST-SSDF-0009`). Reject any waiver targeting `nonWaivableRules`.

## Non-Normative Note: Upcoming SP 800-218 Rev. 1 Draft

Do not fail compliance checks on draft NIST SP 800-218 Rev. 1 practice IDs while Rev. 1 stays draft.
Note optional update-delivery hygiene for upcoming draft practice `PS.4` (Reliable Software Updates) as non-blocking only.
