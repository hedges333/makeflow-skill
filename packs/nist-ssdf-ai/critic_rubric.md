# Target 40 Critic Rubric: NIST SP 800-218A (SSDF GenAI Profile) Compliance Pack

Apply this public-domain checklist alongside Makeflow's Six Pillars Adversarial Review whenever `nist-ssdf-ai` is active.
All normative checks anchor on NIST SP 800-218A Final (July 26, 2024) practices (`PO`, `PS`, `PW` including `PW.3`, and `RV`).

## Normative NIST SP 800-218A Verification Checklist

1. **Dataset Provenance and Poisoning Controls (`PW.3`, `PS.1`)**: Confirm training, fine-tuning, evaluation, and alignment datasets record immutable lineage, checksums, license rights, and poisoning checks (`SCAR-PACK-NIST-SSDF-AI-0003`).
2. **Pinned Model Revisions and Safe Deserialization (`PS.1`, `PS.2`, `PW.4`)**: Verify remote model and dataset downloads pin immutable 40-character commit SHAs (`SCAR-PACK-NIST-SSDF-AI-0004`). Confirm weights load via `safetensors` or `torch.load(..., weights_only=True)` and reject `trust_remote_code=True` (`SCAR-PACK-NIST-SSDF-AI-0005`, `SCAR-PACK-NIST-SSDF-AI-0006`).
3. **Inference, Prompt, and Tool-Call Boundaries (`PW.1`, `PW.2`, `PW.6`, `PW.9`)**: Confirm system instructions stay isolated from untrusted retrieved documents and user inputs (`SCAR-PACK-NIST-SSDF-AI-0009`). Verify model outputs never flow into `eval`, `exec`, `os.system`, or `shell=True` without strict allowlist validation (`SCAR-PACK-NIST-SSDF-AI-0008`).
4. **Evaluation Benchmarks and Red-Team Coverage (`PW.8`, `RV.1`, `RV.2`, `RV.3`)**: Confirm model and prompt updates carry reproducible evaluation receipts and red-team safety evidence when enabled (`SCAR-PACK-NIST-SSDF-AI-0010`). Verify safety incidents add permanent regression tests (`SCAR-PACK-NIST-SSDF-AI-0012`).
5. **Acquirer Vetting and Secret Isolation (`PO.1`, `PO.2`, `PO.5`, `PS.3`)**: Confirm third-party models, adapters, and hosted APIs undergo provenance and data-retention review (`SCAR-PACK-NIST-SSDF-AI-0001`, `SCAR-PACK-NIST-SSDF-AI-0011`). Verify AI provider API keys stay outside source files and training runners isolate ambient secrets (`SCAR-PACK-NIST-SSDF-AI-0002`, `SCAR-PACK-NIST-SSDF-AI-0007`).
6. **Waiver Auditability (`PW.7`, `PO.1`)**: Verify strict-mode waivers record a human approver, rationale, and valid expiry. Reject any waiver targeting `nonWaivableRules`.
