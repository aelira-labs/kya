/**
 * kya — Know Your Agent
 *
 * Trust scoring for AI agents. Check any wallet's trust score,
 * verify ERC-8004 identity, get tier. Zero dependencies.
 *
 * Free:  check, verify, tier, batch, framework
 * Paid:  deepAnalysis ($0.01 via x402)
 *
 * @example
 *   import kya from 'agent-kya';
 *   const result = await kya.check('0x...');
 *   console.log(result.score, result.tier);
 */

const DEFAULT_API = 'https://x402.asterpay.io';

// ── Types ────────────────────────────────────────────────────────

export interface TrustResult {
  score: number;
  tier: 'open' | 'verified' | 'trusted' | 'enterprise';
  address: string;
  blocked: boolean;
  components?: {
    identity: number;
    onchain: number;
    behavioral: number;
    attestation: number;
  };
}

export interface VerifyResult {
  address: string;
  verified: boolean;
  agentId?: string;
  owner?: string;
  registeredAt?: string;
}

export interface TierResult {
  address: string;
  tier: string;
  maxPerTx: number;
  maxDaily?: number;
  blocked: boolean;
}

export interface DeepAnalysisResult {
  address: string;
  score: number;
  tier: string;
  behavioral: {
    velocityScore: number;
    patternScore: number;
    anomalyFlags: string[];
  };
  recommendation: 'allow' | 'review' | 'block';
}

export interface FrameworkInfo {
  name: string;
  version: string;
  scoring: { min: number; max: number; components: string[] };
  tiers: Array<{
    tier: string;
    scoreRange: string;
    maxPerTx: number | string;
    maxDaily: number | string;
    requirements: string;
  }>;
  endpoints: Record<string, string>;
}

export interface KyaConfig {
  /** Base URL of the KYA API. Defaults to https://x402.asterpay.io */
  baseUrl?: string;
  /** Timeout in ms. Defaults to 10000 */
  timeout?: number;
}

// ── Internal helpers ─────────────────────────────────────────────

let _config: Required<KyaConfig> = {
  baseUrl: DEFAULT_API,
  timeout: 10_000,
};

async function _get<T>(path: string): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), _config.timeout);
  try {
    const res = await fetch(`${_config.baseUrl}${path}`, {
      signal: controller.signal,
      headers: { 'User-Agent': 'kya/0.1' },
    });
    const json = await res.json() as any;
    if (!res.ok) {
      throw new Error(json.error || json.message || `HTTP ${res.status}`);
    }
    return (json.data ?? json) as T;
  } finally {
    clearTimeout(timer);
  }
}

async function _post<T>(path: string, body: unknown): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), _config.timeout);
  try {
    const res = await fetch(`${_config.baseUrl}${path}`, {
      method: 'POST',
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        'User-Agent': 'kya/0.1',
      },
      body: JSON.stringify(body),
    });
    const json = await res.json() as any;
    if (!res.ok) {
      throw new Error(json.error || json.message || `HTTP ${res.status}`);
    }
    return (json.data ?? json) as T;
  } finally {
    clearTimeout(timer);
  }
}

// ── Public API ───────────────────────────────────────────────────

/**
 * Configure the KYA client.
 *
 * @example
 *   kya.configure({ baseUrl: 'https://my-kya-server.com' });
 */
export function configure(config: KyaConfig): void {
  if (config.baseUrl) _config.baseUrl = config.baseUrl.replace(/\/$/, '');
  if (config.timeout) _config.timeout = config.timeout;
}

/**
 * Trust score (0–100) for any wallet address.
 * FREE — no API key, no payment.
 *
 * @example
 *   const { score, tier } = await kya.check('0xABC...');
 */
export async function check(address: string): Promise<TrustResult> {
  return _get<TrustResult>(`/v1/agent/trust-score/${enc(address)}`);
}

/**
 * Verify ERC-8004 agent identity.
 * FREE.
 *
 * @example
 *   const { verified, agentId } = await kya.verify('0xABC...');
 */
export async function verify(address: string): Promise<VerifyResult> {
  return _get<VerifyResult>(`/v1/agent/verify/${enc(address)}`);
}

/**
 * Get trust tier and transaction limits.
 * FREE.
 *
 * @example
 *   const { tier, maxPerTx } = await kya.tier('0xABC...');
 */
export async function tier(address: string): Promise<TierResult> {
  return _get<TierResult>(`/v1/agent/tier/${enc(address)}`);
}

/**
 * Batch trust check (max 10 addresses).
 * FREE.
 *
 * @example
 *   const results = await kya.batchCheck(['0xABC...', '0xDEF...']);
 */
export async function batchCheck(addresses: string[]): Promise<TrustResult[]> {
  return _post<TrustResult[]>('/v1/agent/trust-score/batch', { addresses });
}

/**
 * Deep behavioral analysis.
 * PAID — $0.01 per query via x402 (USDC on Base).
 *
 * @example
 *   const deep = await kya.deepAnalysis('0xABC...');
 *   console.log(deep.recommendation); // 'allow' | 'review' | 'block'
 */
export async function deepAnalysis(address: string): Promise<DeepAnalysisResult> {
  return _get<DeepAnalysisResult>(`/v1/agent/deep-analysis/${enc(address)}`);
}

/**
 * KYA framework info (scoring, tiers, endpoints).
 * FREE.
 */
export async function framework(): Promise<FrameworkInfo> {
  return _get<FrameworkInfo>('/v1/agent/framework');
}

/**
 * Quick boolean: does this address meet a minimum trust score?
 * FREE.
 *
 * @example
 *   if (await kya.isTrusted('0xABC...', 50)) { // proceed }
 */
export async function isTrusted(address: string, minScore = 50): Promise<boolean> {
  const result = await check(address);
  return result.score >= minScore && !result.blocked;
}

function enc(s: string): string {
  return encodeURIComponent(s);
}

// ── Default export ───────────────────────────────────────────────

const kya = {
  check,
  verify,
  tier,
  batchCheck,
  deepAnalysis,
  framework,
  isTrusted,
  configure,
};

export default kya;
