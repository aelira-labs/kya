# x402r Multi-Arbiter Architecture

> **Status:** Draft v0.5 — Release Candidate  
> **Author:** AsterPay (Petteri)  
> **Date:** April 2026  
> **Scope:** Trust-weighted arbiter routing for x402r delivery protection  
> **Changelog:**  
> - v0.5: Appeal window = filing deadline (escrow locked until dispute resolved), DCL size limit with reject policy, Operator Bond (500 USDC) for Fast Release (solves EOA lien), DCL bypass for exact payments, staggered health check algorithm, governance transition in Design Decisions.  
> - v0.4: Definitions/Actors, Audience, Delivery Capture Layer, gas/batching analysis, composite depth limit, clawback details, unified routing matrix, Part I/II structure, MUST/SHOULD language, routerId rename, appeal cost fix, KB threshold alignment.  
> - v0.3: Tier-based dispute windows, arbiter reputation-based weight, risk-based staking tiers, MIME safety, Meta-Arbiter transparency.  
> - v0.2: Security & Game Theory, Fee Model, Dispute Escalation, Latency Model, Privacy, Monitoring, backward compatibility fix.

---

## Abstract

The current x402r refund protocol assumes a single arbiter per operator. As the agent economy scales, APIs will require heterogeneous verification: from simple HTTP checks to semantic AI output evaluation and regulated financial data verification.

This document proposes a multi-arbiter architecture where KYA Trust Score and content type jointly route disputes to specialized arbiters, while maintaining backward compatibility and an open, stake-based arbiter ecosystem.

### Audience

- x402r core protocol maintainers
- Arbiter operators building third-party arbiters
- Router implementers (e.g., AsterPay KYA Router)

### Non-Goals

- Full economic specification for all x402 payments
- Governance constitution for future DAOs
- Complete privacy/ZK design (outlines future direction only)
- Multi-chain arbiter registry (Base-only for v1; see Future Work)

---

## Definitions

| Term | Definition |
|------|-----------|
| **Payer** | AI agent or wallet paying for a resource via x402/x402r |
| **Operator** | API/resource server receiving funds and serving content |
| **Arbiter** | Service that verifies delivery and returns an `ArbiterVerification` result |
| **Meta-Arbiter** | Governance-level arbiter of last resort for disputed decisions |
| **Router** | Off-chain service (KYA Router) that selects arbiters and composite strategies |
| **Registry** | On-chain `IArbiterRegistry` contract storing arbiter records and stakes |
| **Delivery Capture Layer** | Infrastructure that records API response body + metadata for arbiter verification |
| **KYA** | Know Your Agent — AsterPay's trust scoring system, 0–100 |
| **Tier** | Discrete trust band: Open (0–19), Verified (20–49), Trusted (50–79), Enterprise (80–100) |
| **Clawback** | On-chain claim allowing a Payer to recover funds after fast release, within the appeal window |

---

# Part I — Core Specification

## 1. Problem

Today's x402r landscape has three limitations:

1. **Single arbiter per operator** — The `commerce` accept specifies one arbiter. Every transaction type gets the same verification regardless of content, risk, or trust level.

2. **One-size-fits-all verification** — A heuristic check (HTTP status + body length) works for simple APIs but fails for nuanced content like AI-generated text, financial calculations, or streaming data.

3. **No trust differentiation** — A first-time anonymous agent and a long-running verified agent both go through the same arbiter with the same strictness, creating unnecessary friction for trusted agents and insufficient protection for unknown ones.

## 2. Design Goals

**MUST:**
- Trust-weighted routing: Higher KYA scores → lighter verification
- Content-aware selection: Arbiter chosen based on expected response type
- Backward compatible: Existing single-arbiter deployments MUST continue working
- On-chain verifiable: Arbiter selection and decisions MUST be auditable
- Economically sound: Clear fee model defining who pays

**SHOULD:**
- Open ecosystem: Third parties SHOULD be able to register arbiters with staking
- Parallel execution: Multiple arbiters SHOULD verify concurrently
- Privacy-preserving: Arbiters SHOULD receive tier only, not exact Payer score

## 3. Arbiter Taxonomy

### 3.1 Arbiter Types

| Type | Speed | Cost | Use Case |
|------|-------|------|----------|
| **Heuristic** | <100ms | Free–$0.0001 | HTTP status, response size, format validation, schema compliance |
| **AI Content** | 1–5s | $0.001–$0.01 | Garbage detection, semantic matching, factual accuracy, coherence |
| **Domain** | 0.5–10s | $0.001–$0.05 | Financial data accuracy, code compilation, regulatory compliance |
| **Attestation** | <200ms | $0.0001 | Third-party oracle verification (Chainlink, InsumerAPI attestations) |
| **Composite** | Varies | Sum of parts | Chains multiple arbiters with AND/OR/majority logic. Max depth = 1 (a Composite MUST NOT contain another Composite) |

### 3.2 Arbiter Interface

Every arbiter MUST expose a standard verification endpoint:

```typescript
interface ArbiterVerification {
  arbiterId: string;
  approved: boolean;
  confidence: number;      // MUST be in [0.0, 1.0]; values outside are invalid
  reason: string;
  evidence?: string;       // IPFS hash or inline proof
  processingTimeMs: number; // MUST be populated for every verification
  version: string;         // semver of the arbiter interface
}

interface ArbiterCapabilities {
  arbiterId: string;
  name: string;
  type: 'heuristic' | 'ai' | 'domain' | 'attestation' | 'composite';
  supportedContentTypes: string[];  // MIME types
  slaMs: number;                    // max response time guarantee
  feePerVerification: string;       // USDC amount (6 decimals)
  feePayer: 'operator';             // fixed in v0.5; only 'operator' is valid
  trustScoreRange: {
    min: number;
    max: number;
  };
  operator: string;    // ERC-8004 agent ID
  version: string;     // semver: MAJOR.MINOR.PATCH
  minProtocolVersion: string;
  dataRetention: {
    retainsResponseBody: boolean;
    retentionPeriodHours: number;  // 0 = no retention
    encryptedAtRest: boolean;
  };
}
```

### 3.3 Confidence Thresholds

| Confidence | Interpretation | Action |
|-----------|----------------|--------|
| ≥ 0.8 | High | Accept arbiter decision as-is |
| 0.5–0.79 | Medium | Accept, flag for monitoring. For high-value transactions (>10x agent's historical avg), Router MAY escalate |
| 0.3–0.49 | Low | Escalate to next arbiter in chain or human review |
| < 0.3 | Very low | Treat as inconclusive; trigger dispute escalation (Section 11) |

### 3.4 Example Arbiters

| Arbiter ID | Type | Content | Score Range | Operator |
|------------|------|---------|-------------|----------|
| `asterpay-kya` | Heuristic | `*/*` | 0–100 | AsterPay |
| `asterpay-ai-quality` | AI Content | `application/json`, `text/*` | 0–49 | AsterPay |
| `backtrack-garbage` | AI Content | `*/*` | 0–100 | BackTrackCo |
| `financial-accuracy` | Domain | `application/json` | 0–49 | TBD |
| `schema-validator` | Heuristic | `application/json` | 0–100 | Community |

## 4. Trust-Weighted Routing

### 4.1 Unified Routing Matrix

This table is the single source of truth for tier → scheme → escrow → verification → appeal mapping:

| Tier | KYA | Scheme | Escrow | Verification | Appeal Window | Dispute Mechanism |
|------|-----|--------|--------|-------------|--------------|-------------------|
| Enterprise | 80–100 | `exact` | None | 5% sampling audit (post-hoc) | N/A | N/A (direct payment) |
| Trusted | 50–79 | `exact` or `commerce` | Fast release + clawback | Single heuristic arbiter (sync) | 1 hour (clawback right) | On-chain clawback claim |
| Verified | 20–49 | `commerce` | Lock: `base + SLAs + 300s` | Heuristic + AI (parallel, deferred) | 5 min (filing deadline) | Appeal → secondary arbiter |
| Open | 0–19 | `commerce` | Lock: `base + SLAs + 3600s` | Composite strict (heuristic + AI + domain) | 1 hour (filing deadline) | Appeal → secondary → Meta-Arbiter |

**Appeal window semantics:** The appeal window is the *filing deadline* — the Payer must submit their appeal within this period. Once an appeal is filed, the escrow MUST remain locked until the entire escalation chain (secondary arbiter → Meta-Arbiter if needed) is resolved, regardless of the original appeal window duration. No funds are released while an active dispute exists.

**Escrow duration formula:**
```
escrowDuration = BASE_PERIOD(60s) + sum(arbiter_SLAs) + APPEAL_WINDOW(tier)
```

### 4.2 Score Volatility Guard

Trust-weighted routing MUST NOT rely solely on absolute KYA score:

- **Score age**: Agents MUST maintain a tier for ≥ 30 days before full tier benefits apply.
- **Score velocity**: If score increased by > 20 points in 7 days, agent remains in previous tier for 7-day cooling period.
- **Transaction anomaly**: Transaction value > 10x agent's historical average → automatic tier downgrade for that transaction.

If volatility guard downgrades the effective tier, the Router MUST record both the base tier and effective tier in the routing log.

### 4.3 Routing Algorithm

```
Payer requests resource → Operator returns 402

Router receives routing request:
  1. Query KYA for Payer trust score + score history
  2. Apply volatility guard → determine effective tier
  3. Match content type to available arbiters
  4. Select arbiter(s):
     a. Content type compatibility
     b. Trust tier requirements
     c. Cost optimization (cheapest meeting requirements)
     d. SLA (fastest meeting accuracy threshold)
  5. Include arbiterConfig in commerce accept

After delivery:
  6. Delivery Capture Layer records response body + metadata
  7. Router dispatches to arbiter(s) — sync or deferred per type
  8. Composite resolution determines outcome
  9. release() or refundInEscrow() called on-chain
```

### 4.4 Composite Resolution

| Strategy | Logic | Use Case |
|----------|-------|----------|
| **All** | Every arbiter MUST approve | High-value, low-trust |
| **Majority** | >50% weighted approval | Standard multi-arbiter |
| **Any** | At least one approves | Redundancy / fallback |
| **Weighted** | Sum of (confidence × effectiveWeight) > threshold | Nuanced decisions |

```typescript
interface CompositeStrategy {
  strategy: 'all' | 'majority' | 'any' | 'weighted';
  arbiters: Array<{
    arbiterId: string;
    weight: number;
  }>;
  threshold?: number;        // for 'weighted', 0.0–1.0
  timeoutMs: number;
  timeoutPolicy: 'approve_partial' | 'reject' | 'fallback';
  maxDepth: 1;               // Composite MUST NOT contain another Composite
}
```

**Timeout handling:**
- `approve_partial`: resolve with available results (skip timed-out arbiter)
- `reject`: treat timeout as rejection
- `fallback`: route to next available arbiter of same type

## 5. Latency Model

### 5.1 Verification Modes

| Arbiter Type | Mode | Behavior |
|-------------|------|----------|
| Heuristic (<100ms) | **Synchronous** | Verify inline before returning 200. No UX impact. |
| AI Content (1–5s) | **Deferred** | Return 200 immediately; escrow holds funds. Verification runs async. |
| Domain (0.5–10s) | **Deferred** | Same as AI Content. |
| Composite | **Parallel + Deferred** | All arbiters run in parallel. |

### 5.2 Deferred Verification Flow

```
1. Payer sends payment → escrow locks funds
2. Operator returns 200 with response body
3. Delivery Capture Layer stores response body + metadata (Section 5.4)
4. Router dispatches to selected arbiter(s) asynchronously
5. Arbiter(s) return ArbiterVerification within SLA
6. Composite resolution determines outcome
7. release() or refundInEscrow() on-chain
8. Payer receives notification via status endpoint
```

**Verification status endpoint:**
```
GET /v1/x402r/verification/:paymentId
```

```json
{
  "paymentId": "0xabc…",
  "status": "pending" | "verified" | "rejected" | "disputed" | "clawback_filed",
  "arbiters": [
    { "arbiterId": "asterpay-kya", "status": "approved", "confidence": 0.95 },
    { "arbiterId": "asterpay-ai-quality", "status": "pending" }
  ],
  "estimatedCompletionMs": 2400
}
```

### 5.3 Fast Release with Clawback (Trusted Tier)

For Trusted agents (KYA 50–79), capital velocity is critical. Funds are released immediately upon arbiter approval:

```
1. Arbiter approves → release() called immediately
2. Payer retains 1-hour clawback window
3. To file clawback:
   POST /v1/x402r/clawback/:paymentId
   → generates on-chain clawback claim signed by Payer
4. Meta-Arbiter reviews (secondary arbiter re-verifies independently)
5. If upheld:
   - Clawback is deducted from Operator's registry bond (see below)
   - If bond insufficient: Operator's future commerce-scheme payments are held until recovered (30-day max)
   - If still unrecovered after 30 days → Meta-Arbiter adjudicates final resolution
6. If rejected: clawback dismissed, Payer loses appeal fee
```

**Operator Bond (required for Fast Release):** Operators utilizing Fast Release (Trusted tier) MUST post a minimum operator bond (500 USDC) in the registry to cover potential clawbacks. Clawbacks are deducted directly from this bond — no EOA lien required. Operators without a bond are restricted to standard Verified-tier escrow locks. This avoids the EOA garnishment problem (smart contracts cannot enforce liens on EOA wallets).

### 5.4 Delivery Capture Layer

The Delivery Capture Layer (DCL) is the infrastructure component that records API responses for arbiter verification. It sits between the Operator and the Payer:

**What DCL stores:**

| Field | Required | Retention |
|-------|----------|-----------|
| Response body (up to size limit) | Yes | Until verification complete + appeal window |
| HTTP status code | Yes | Same |
| Response headers (Content-Type, Content-Length) | Yes | Same |
| Timestamp | Yes | Permanent (on-chain hash) |
| Request URL + method | Yes | Same |
| Response body hash (SHA-256) | Yes | Permanent (on-chain) |

**How it works:**
- Phase 1: The Router itself acts as DCL — it proxies the verification request and captures the response. Arbiter receives the body from Router.
- Phase 2+: DCL becomes a separate service. Response body hash is stored on-chain; full body in encrypted temporary storage (auto-deleted after appeal window expires).
- The response body hash on-chain ensures that arbiter verification is binding — the exact response verified is cryptographically linked to the payment.

**Response size limit:** Default 1MB. If the response body exceeds the limit, DCL MUST reject the delivery, trigger `refundInEscrow()`, and log reason `DCL_SIZE_LIMIT_EXCEEDED`. Operators MUST ensure responses for `commerce`-scheme endpoints stay within the limit. Operators MAY declare a custom limit (up to 5MB) in their `x402r` config; the Router respects this if the selected arbiters support it.

**Privacy:** DCL MUST NOT retain response bodies beyond the appeal window. Hash-only retention is permanent for audit purposes.

## 6. Arbiter Registry

### 6.1 On-Chain Registry

```solidity
interface IArbiterRegistry {
    struct ArbiterRecord {
        address arbiterAddress;
        bytes32 arbiterId;           // keccak256 of string ID
        uint8 arbiterType;           // heuristic=0, ai=1, domain=2, attestation=3, composite=4
        uint256 feePerVerification;  // USDC, 6 decimals
        uint256 slaMs;
        uint16 minTrustScore;        // 0–100
        uint16 maxTrustScore;        // 0–100
        bool active;
        address operator;            // MUST have valid ERC-8004 registration
        uint256 stakeAmount;
        uint256 registeredAt;
        uint256 totalVerifications;
        uint256 slashCount;
    }

    event ArbiterRegistered(bytes32 indexed arbiterId, address indexed arbiterAddress, address operator, uint256 stakeAmount);
    event ArbiterDeactivated(bytes32 indexed arbiterId);
    event ArbiterSlashed(bytes32 indexed arbiterId, uint256 amount, string reason);
    event VerificationRecorded(bytes32 indexed arbiterId, bytes32 indexed paymentId, bool approved);

    /// @notice Register arbiter. msg.sender MUST have ERC-8004 identity.
    ///         Stake MUST meet minimum for arbiterType (see 6.2).
    function register(ArbiterRecord calldata record) external;

    function deactivate(bytes32 arbiterId) external;

    /// @notice Returns arbiter record. For bulk queries, use off-chain indexer (subgraph).
    function getArbiter(bytes32 arbiterId) external view returns (ArbiterRecord memory);

    /// @notice Record verification. MUST revert if msg.sender != selectedArbiter[paymentId].
    function recordVerification(bytes32 paymentId, bool approved, bytes calldata evidence) external;

    /// @notice Slash stake. Only callable by governance multisig or dispute contract.
    function slash(bytes32 arbiterId, uint256 amount, string calldata reason) external;
}
```

**Indexing:** `getArbitersForTier()` is expensive on-chain with many arbiters. The Router SHOULD use an off-chain indexer (subgraph) for reads, and only write operations go on-chain.

### 6.2 Registration Requirements

| Requirement | Details |
|------------|---------|
| ERC-8004 Identity | Operator MUST have registered on-chain agent identity |
| Risk-Based Stake | See tiered table below |
| Probation | First 30 days: 0.5x weight in composite decisions |
| SLA Declaration | MUST declare max response time; monitored by Router |
| Capability Document | MUST publish `/.well-known/x402r-arbiter.json` |

**Tiered Staking:**

| Arbiter Type | Minimum Stake | Rationale |
|-------------|--------------|-----------|
| Heuristic / Community | 100 USDC | Low blast radius |
| Attestation | 500 USDC | Relies on external oracle |
| AI Content | 1,000 USDC | Subjective decisions |
| Domain | 1,000 USDC | Specialized but consequential |
| Composite | 5,000 USDC | Orchestrates multiple arbiters |

In future phases, governance MAY sponsor stakes for community arbiters with strong track records but limited capital.

### 6.3 Off-Chain Capabilities

```json
{
  "arbiterId": "backtrack-garbage",
  "name": "AI Garbage Detection Arbiter",
  "version": "1.0.0",
  "type": "ai",
  "operator": "erc8004:backtrackco",
  "endpoint": "https://arbiter.backtrack.co/verify",
  "supportedContentTypes": ["*/*"],
  "trustScoreRange": { "min": 0, "max": 100 },
  "slaMs": 5000,
  "feePerVerification": "0.001000",
  "dataRetention": {
    "retainsResponseBody": false,
    "retentionPeriodHours": 0,
    "encryptedAtRest": true
  }
}
```

**Discovery:** `GET /.well-known/x402r-arbiter.json`

**Aggregation:** Router maintains local index via pull (periodic crawl of registered arbiter endpoints). Arbiters MAY also push updates via `POST /v1/x402r/arbiter/register`. On-chain registry is source of truth.

### 6.4 Gas Cost & Scalability

On-chain `recordVerification` per transaction does not scale for high-volume micropayments:

| Scenario | On-chain calls | Est. gas (Base) | Cost vs. API price |
|----------|---------------|----------------|--------------------|
| Single heuristic, $0.01 API | 1 | ~$0.001 | 10% |
| Composite (3 arbiters), $0.01 API | 3 | ~$0.003 | 30% |
| Composite (3 arbiters), $0.001 API | 3 | ~$0.003 | 300% — unviable |

**Mitigation — Off-chain batching (Phase 2+):**
- Arbiters sign verification results off-chain (EIP-712 typed signatures).
- Router collects signed results and submits batch `recordVerifications()` on-chain periodically (every N minutes or every M verifications).
- On-chain state is eventually consistent; dispute escalation triggers immediate on-chain settlement.
- Phase 1: direct on-chain recording (acceptable for low volume).

## 7. KYA as Arbiter Router

### 7.1 Why KYA Routes

1. **Already computed** — every x402r transaction queries KYA for scheme selection.
2. **Multi-signal** — 7 on-chain components provide nuanced trust.
3. **Third-party attested** — InsumerAPI adds 4 cryptographically signed signals.
4. **Tier-aligned** — KYA tiers map directly to arbiter strictness.

### 7.2 Router Flow

```
                    ┌─────────────────┐
                    │   Payer Agent    │
                    │  (wallet: 0x…)  │
                    └────────┬────────┘
                             │ x402 payment
                             ▼
                    ┌─────────────────┐
                    │   KYA Router    │
                    │  Score: 35      │
                    │  Tier: Verified │
                    └────────┬────────┘
                             │ parallel dispatch
                    ┌────────┴────────┐
                    ▼                 ▼
           ┌──────────────┐  ┌──────────────┐
           │  Heuristic   │  │  AI Content  │
           │  (sync)      │  │  (deferred)  │
           └──────┬───────┘  └──────┬───────┘
                  │                  │
                  ▼                  ▼
           ┌─────────────────────────────┐
           │    Composite Resolution     │
           │   strategy: "all"           │
           │   timeoutMs: 10000          │
           └─────────────┬───────────────┘
                         │
                    ┌────┴────┐
                    ▼         ▼
              release()   refund()
```

### 7.3 Router Resilience

| Failure Mode | Mitigation |
|-------------|------------|
| Router down | Operator falls back to single default arbiter. Payments still work. |
| Router compromised | On-chain routing log enables post-hoc audit. Governance MAY set router to safe default and force fallback until new router deployed. |
| Router overloaded | Rate limiting per operator. Cached routing for repeat payers (TTL: 5 min). |
| DCL latency (Phase 1) | DCL proxy adds 50–150ms per request. For Trusted/Enterprise `exact` payments, DCL is NOT in the request path (direct Payer → Operator). DCL proxy is only active when `scheme: commerce` is used. |
| Stale KYA scores | 60s TTL cache. If KYA down, last-known score with automatic -1 tier downgrade. |

### 7.4 Router API

```
GET /v1/x402r/route/:payerAddress
```

```json
{
  "payerAddress": "0x1234…",
  "trustScore": 35,
  "tier": "verified",
  "effectiveTier": "verified",
  "volatilityFlag": false,
  "scheme": "commerce",
  "selectedArbiters": [
    { "arbiterId": "asterpay-kya", "type": "heuristic", "weight": 1, "mode": "sync" },
    { "arbiterId": "asterpay-ai-quality", "type": "ai", "weight": 2, "mode": "deferred" }
  ],
  "compositeStrategy": "all",
  "timeoutMs": 10000,
  "timeoutPolicy": "reject",
  "estimatedVerificationTime": "3200ms",
  "estimatedVerificationCost": "0.001100",
  "feePayer": "operator",
  "escrowDuration": 365,
  "appealWindow": 300
}
```

## 8. Commerce Accept Extension

The `commerce` accept includes multi-arbiter routing via a **separate `arbiterConfig` field**:

```json
{
  "scheme": "commerce",
  "network": "eip155:8453",
  "amount": "0.01",
  "payTo": "0x…",
  "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
  "extra": {
    "x402r": {
      "operator": "0x…",
      "escrowDuration": 365,
      "refundable": true,
      "arbiter": "asterpay-kya",
      "arbiterConfig": {
        "routerId": "asterpay-router-v1",
        "selectedArbiters": ["asterpay-kya", "asterpay-ai-quality"],
        "compositeStrategy": "all",
        "timeoutMs": 10000,
        "payerTier": "verified",
        "feePayer": "operator",
        "x402rProtocolVersion": "0.5.0"
      }
    }
  }
}
```

**Backward compatibility:** `arbiter` remains a string for legacy clients. `arbiterConfig` is the new structured field. Legacy clients ignore unknown fields; updated clients read `arbiterConfig` when present. The `routerId` is distinct from arbiter IDs to avoid confusion.

## 9. Versioning

### 9.1 Semver Policy

- **MAJOR**: Breaking changes to `ArbiterVerification` schema.
- **MINOR**: Backward-compatible additions.
- **PATCH**: Bug fixes, docs.

### 9.2 Capability Negotiation

Router checks `version` and `minProtocolVersion` at registration and before verification. Incompatible MAJOR → reject.

### 9.3 Deprecation

- 6-month notice before MAJOR bump.
- Old MAJOR supported 12 months after new release.

## 10. Arbiter Reputation

### 10.1 Metrics

| Metric | Source | Signal |
|--------|--------|--------|
| Total verifications | On-chain events | Volume |
| Approval rate | approved / total | Quality (suspicious if <80% or >99%) |
| Dispute rate | Disputes after arbiter approved | Accuracy |
| Response time (p95) | Router telemetry | SLA compliance |
| Operator KYA score | KYA of arbiter's operator | Trust baseline |
| Stake amount | Registry | Skin-in-the-game |
| Age | `registeredAt` | Longevity |

### 10.2 Arbiter Trust Score & Effective Weight

Arbiters get a derived trust score (0–100) from the metrics above. For composite strategies, each arbiter's effective weight is:

```
effectiveWeight_i = declared_weight_i × (arbiter_reputation_score_i / 100)
```

New arbiters in probation (first 30 days or <100 verifications): `arbiter_reputation_score = 50` (0.5x effective weight).

Trust is earned per-arbiter, NOT inherited from the operator. A trusted operator running a new arbiter still starts at 0.5x.

### 10.3 Slashing

| Violation | Slash | Trigger |
|-----------|-------|---------|
| Proven collusion | 100% of stake | Governance vote |
| Consistent false approvals (>20% dispute rate, 100+ verifications) | 10% per incident | Automatic |
| SLA violations (>10% timeout in 24h) | 5% | Automatic |
| Capability endpoint down 7+ days | Deactivation | Router health check |

## 11. Dispute Escalation

### 11.1 Appeal Process

```
1. APPEAL WINDOW (tier-specific, see Section 4.1)
   POST /v1/x402r/dispute/:paymentId
   { "reason": "...", "evidence": "ipfs://..." }

2. SECONDARY VERIFICATION
   Different arbiter re-verifies (blind — does not know original result)

3. RESOLUTION
   Agree with original → decision stands
   Disagree → escalate to Meta-Arbiter

4. META-ARBITER (final)
   Reviews all evidence. Decision is final and on-chain.
```

### 11.2 Appeal Costs

| Appellant | Cost | Refund |
|-----------|------|--------|
| Payer appeals `approved` | max(0.01 USDC, 1% of tx value) | Refunded if appeal succeeds |
| Operator appeals `rejected` | max(0.01 USDC, 1% of tx value) | Refunded if appeal succeeds |

### 11.3 Meta-Arbiter

- **Phase 1–2:** AsterPay multisig (3-of-5).
- **Phase 3+:** DAO-governed council.

**Transparency:** Every Meta-Arbiter decision is stored with full evidence:
- Decision hash on-chain (immutable).
- Evidence bundle on IPFS (original response, arbiter verdicts, appeal reason, rationale). CID linked on-chain.
- Enables retroactive DAO audit of all early-stage decisions.

## 12. Security & Game Theory

### 12.1 Threat Model

| Threat | Severity | Mitigation |
|--------|----------|------------|
| Arbiter Collusion | Critical | Random challenge (2–5% parallel re-verification by independent arbiter). Arbiter rotation. Staking + slashing. |
| Sybil Arbiter Attack | Critical | Risk-based staking. ERC-8004 identity. 30-day probation (0.5x weight). Reputation-based weight, not operator KYA. |
| Trust Score Gaming | High | Volatility guard (Section 4.2). Transaction anomaly detection. Behavioral pattern monitoring. |
| Content-Type Spoofing | High | Shallow MIME detection (first 512 bytes, no deep parsing, no regex — avoids ReDoS). Universal heuristic baseline on every transaction. |
| Router Compromise | Critical | On-chain routing log. Governance emergency switch. Multi-router in Phase 4. |
| Data Exfiltration | Medium | Tier-only visibility. Data retention requirements. ZK verification future (Phase 4+). |

### 12.2 What Arbiters See

| Data | Visibility |
|------|-----------|
| API response body | Full (needed for verification) |
| Payer wallet address | Visible |
| Payer KYA score | **Tier only** — prevents score-targeting |
| Payer transaction history | Not visible |
| Operator identity | Visible |

## 13. Fee Model

### 13.1 Operator Pays

The **Operator** pays all verification fees. The Operator sells the product, benefits from trust, and can factor costs into API pricing.

### 13.2 Fee Flow

```
Payer pays:     $0.01 (API price) → Escrow
Operator pays:  $0.0011 (verification) → Arbiter(s) + Router

Approved:  Escrow → $0.01 to Operator. Net = $0.01 - $0.0011 = $0.0089
Rejected:  Escrow → $0.01 refund to Payer. Operator still pays verification fee.
```

### 13.3 Fee Breakdown

| Component | Amount | Recipient |
|-----------|--------|-----------|
| Arbiter fee | `feePerVerification` from capabilities | Arbiter operator |
| Routing fee | 5% of total arbiter fees (floor, 6 decimals) | Router (AsterPay) |

All calculations use USDC 6-decimal precision. No floating-point arithmetic.

## 14. Privacy & Data Handling

### 14.1 Data Retention

Third-party arbiters MUST declare retention in capabilities:
- `retainsResponseBody: false` — preferred.
- `retainsResponseBody: true` — MUST specify `retentionPeriodHours` (max 720h) and `encryptedAtRest: true`.

### 14.2 Regulatory Note

Arbiters processing API responses that contain PII are data processors under GDPR (Art. 28). Operators deploying multi-arbiter verification with EU-originating data SHOULD ensure processor agreements are in place. The preferred long-term solution is ZK verification (Phase 4+) where arbiters prove response validity without seeing content.

---

# Part II — Operational Guidance & Future Work

## 15. Implementation Phases

### Phase 1: Router API (current infrastructure)
- `GET /v1/x402r/route/:address` endpoint [Section 7.4]
- KYA-based tier routing with volatility guard [Section 4.2]
- Single arbiter (`asterpay-kya`), `arbiterConfig` in commerce accept [Section 8]
- Verification status endpoint [Section 5.2]
- Delivery Capture Layer (Router-integrated) [Section 5.4]
- Direct on-chain `recordVerification` [Section 6.4]

### Phase 2: Multi-Arbiter
- Composite strategies: all, majority, any, weighted [Section 4.4]
- Parallel arbiter execution [Section 5.1]
- BackTrackCo arbiter registration [Section 3.4]
- Dispute escalation with AsterPay multisig Meta-Arbiter [Section 11]
- Operator fee collection [Section 13]
- Off-chain batched verification recording [Section 6.4]

### Phase 3: Open Registry
- On-chain registry with tiered staking [Section 6.2]
- ERC-8004 identity requirement
- Probation + reputation tracking [Section 10]
- Slashing [Section 10.3]
- Random challenge verification (anti-collusion) [Section 12.1]
- `/.well-known/x402r-arbiter.json` discovery + aggregation [Section 6.3]

### Phase 4: Advanced
- Content-type-aware MIME selection
- Multi-router support (Operator chooses)
- ZK-proof arbiters for sensitive content [Section 14.2]
- DAO-governed Meta-Arbiter [Section 11.3]
- Arbiter marketplace with fee competition

## 16. Monitoring & Observability

### 16.1 Key Metrics

| Metric | Alert Threshold |
|--------|----------------|
| Verification latency (p95) | > 2x declared SLA |
| Arbiter approval rate | < 80% or > 99% |
| Dispute rate | > 5% of transactions |
| Router uptime | < 99.5% / 24h |

### 16.2 Arbiter Health

Router performs staggered health checks. Each arbiter is checked once per `max(60s, 60s × ceil(arbiterCount / 10))` with random jitter (±20%) to avoid thundering herd:
- `GET /.well-known/x402r-arbiter.json` → capability check
- Synthetic test verification → SLA check
- 3 consecutive failures → "degraded" (excluded from routing)
- 24h degraded → "inactive" (requires re-registration)

### 16.3 Public Stats

```
GET /v1/x402r/arbiters/stats
```

Aggregate only: total verifications, approval rates, avg latency, active count. No per-transaction or per-Payer data.

## 17. Future Work

- **Multi-chain registry**: Constraint analysis needed for cross-chain arbiter state sync. Base-first does not lock out future multi-chain — registry contract is deployable per-chain with cross-chain messaging (e.g., LayerZero, Hyperlane) for reputation sync.
- **Geographic distribution**: Region-aware SLA requirements for arbiters. Latency budget per-region.
- **Arbiter bootstrap incentives**: Subsidized staking, revenue sharing, or grant programs for early arbiter operators.
- **Governance transition triggers**: Define conditions for AsterPay multisig → DAO (e.g., >1000 monthly disputes, >10 registered arbiters, >$1M monthly volume).
- **SDK developer experience**: Document how Operators add multi-arbiter support to existing x402r deployments.
- **Router registry**: Phase 4 multi-router requires a router registry (on-chain `routerId` → address mapping). Phase 1–3 uses a single Router (AsterPay); `routerId` is a string identifier only.

## 18. Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Fee payer | Operator | Operator benefits; Payer cost must be predictable |
| Registry governance | Risk-based staking + ERC-8004 | Anti-sybil without excluding indies |
| Staking amounts | 100–5,000 USDC by type | Proportional to blast radius |
| Backward compatibility | Separate `arbiterConfig` field | No silent failures in legacy clients |
| Cross-chain | Base only (Phase 1–3) | Multi-chain deferred, not locked out |
| Payer score to arbiters | Tier only | Prevents score-targeting |
| Router SPoF | Fallback to default arbiter | Pragmatic Phase 1; multi-router Phase 4 |
| Escrow duration | Dynamic, tier-based appeal windows | Capital velocity for trusted; protection for unknown |
| Appeal windows | 0s/clawback (Trusted), 5min (Verified), 1h (Open) | Asymmetric risk by trust level |
| Arbiter weight | Arbiter's own reputation, not operator KYA | Trust earned per-arbiter |
| Enterprise verification | 5% sampling | Deterrence without friction |
| Meta-Arbiter transparency | Decisions on-chain + evidence on IPFS | DAO can retroactively audit |
| Composite depth | Max 1 (no nested composites) | Prevents recursion, bounds latency |
| On-chain recording | Direct Phase 1, batched Phase 2+ | Gas viability for micropayments |
| Appeal cost | max(0.01, 1% of tx) | Anti-spam without blocking legitimate disputes |
| Naming | `routerId` distinct from arbiter IDs | Avoids router/arbiter confusion |
| Governance transition | TBD — candidate triggers: >1000 monthly disputes, >10 arbiters, >$1M volume (Section 17) | Intentionally open; metrics defined, threshold not yet committed |
| Operator bond | 500 USDC MUST for Fast Release | Solves EOA lien problem; bond-based clawback is implementable on-chain |

---

## Feedback

Key areas for input:

- **BackTrackCo**: Does the arbiter interface (Section 3.2) align with `OrConditions`? Does tiered staking (Section 6.2) work for your operators? How does deferred verification (Section 5.2) interact with your escrow contracts?
- **ERC-8004 community**: Should ERC-8004 identity be required from Phase 1 or introduced in Phase 3?
- **x402r SDK maintainers**: What SDK changes enable `arbiterConfig`? Can `recordVerification` access control be added to existing registry?
- **Security reviewers**: Does the threat model (Section 12) cover critical vectors? Are slashing thresholds (Section 10.3) calibrated correctly?

---

*AsterPay — Trust and settlement layer for AI agent commerce*  
*[asterpay.io](https://asterpay.io) · [x402.org/ecosystem](https://x402.org/ecosystem)*
