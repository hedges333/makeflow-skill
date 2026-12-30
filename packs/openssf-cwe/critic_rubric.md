# Target 40 Critic Rubric: OpenSSF Secure Coding and MITRE CWE Top 25 Compliance Pack

Apply this security checklist alongside Makeflow's Six Pillars Adversarial Review whenever `openssf-cwe` is active.
This original rubric uses the MIT license.
It draws from the OpenSSF Concise Guide for Developing More Secure Software (`CC-BY-4.0` / `Apache-2.0`).
It also follows MITRE CWE Top 25 (Copyright The MITRE Corporation, CWE trademark).

## Security Verification Checklist

1. **Trust Boundaries and Allowlist Input Validation (`CWE-22`, `CWE-78`, `CWE-79`, `CWE-89`, `CWE-918`)**: Verify every untrusted input crosses an allowlist validator. Confirm parameterized SQL queries, direct process argument arrays, and context-aware output encoding. Verify canonical path containment and outbound URL allowlists blocking private IPs (`SCAR-PACK-OPENSSF-CWE-0001` through `0004`, `0007`).
2. **Authentication and Authorization Boundaries (`CWE-306`, `CWE-862`, `CWE-863`)**: Confirm every privileged route and mutation enforces server-side authentication, least privilege, and object ownership checks (`SCAR-PACK-OPENSSF-CWE-0008`). Reject client-only or route-obscurity access controls.
3. **Secret Handling and Credential Hygiene (`CWE-798`, `CWE-259`)**: Reject literal passwords, API keys, signing secrets, and PEM private keys in source or fixtures (`SCAR-PACK-OPENSSF-CWE-0006`). Confirm secrets load from secret stores or environment variables and stay redacted from logs and receipts.
4. **Cryptography, TLS, and Safe Defaults (`CWE-295`, `CWE-327`, `CWE-330`, `CWE-942`, `CWE-377`)**: Reject `MD5`, `SHA-1`, `DES`, `RC4`, `ECB`, and non-crypto PRNGs for tokens. Reject disabled TLS verification, wildcard CORS on authenticated APIs, and predictable `/tmp` files (`SCAR-PACK-OPENSSF-CWE-0009` through `0011`).
5. **Deserialization and Dependency Hygiene (`CWE-502`, `CWE-1104`, `CWE-250`)**: Reject untrusted native deserializers (`pickle`, unsafe `yaml.load`, `ObjectInputStream`, `unserialize`, `Marshal.load`, `BinaryFormatter`) (`SCAR-PACK-OPENSSF-CWE-0005`). Confirm pinned dependencies, least-privilege runtime defaults, and optional audit gates (`SCAR-PACK-OPENSSF-CWE-0012`).
6. **Fail-Closed Error Paths and Waiver Governance (`CWE-755`)**: Confirm security exceptions, missing secrets, invalid tokens, and parser errors fail closed (`SCAR-PACK-OPENSSF-CWE-0011`). Verify strict-mode waivers record an approver, rationale, and expiry. Reject any waiver on `nonWaivableRules`.
