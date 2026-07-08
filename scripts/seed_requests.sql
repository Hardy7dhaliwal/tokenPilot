-- Seed ~250 fake ``requests`` rows for the dashboard demo.
-- All rows belong to the demo API key minted by ``seed_api_key.py``.
-- Distributions:
--   * 5 models weighted uniformly: gpt-4o-mini, gpt-4o, claude-3-5-sonnet,
--     gemini-1.5-pro, llama3.1
--   * routing tier 30 / 40 / 30 toward 1 / 2 / 3
--   * status 92 / 5 / 3 success / fallback / error
--   * cache hit 35 % (mostly exact, sometimes semantic with similarity)
--   * compression 25 % of non-cache success rows
--   * timestamps uniform across the last 21 days
--
-- Idempotent: deletes prior demo rows for the given API key first.

\set ON_ERROR_STOP on
\set API_KEY_UUID 'badf944f-bda8-4595-bad8-25497ec69b5a'

BEGIN;

DELETE FROM requests WHERE api_key_id = :'API_KEY_UUID'::uuid;

INSERT INTO requests (
    id,
    api_key_id,
    endpoint,
    model_requested,
    model_used,
    provider,
    status,
    client_request_id,
    input_tokens,
    output_tokens,
    total_tokens,
    cost_input_usd,
    cost_output_usd,
    cost_total_usd,
    cost_baseline_usd,
    savings_routing_usd,
    savings_cache_usd,
    savings_compression_usd,
    latency_ms,
    cache_hit,
    cache_type,
    cache_similarity,
    routing_tier,
    routing_reasoning,
    cascade_attempted,
    cascade_escalated,
    compression_applied,
    compression_input_tokens_before,
    compression_input_tokens_after,
    request_ip,
    user_agent,
    created_at
)
WITH params AS (
    SELECT
        ARRAY['gpt-4o-mini','gpt-4o','claude-3-5-sonnet','gemini-1.5-pro','llama3.1'] AS models,
        ARRAY[0.00015, 0.005, 0.003, 0.00125, 0.0000]::numeric[] AS in_p,
        ARRAY[0.0006, 0.015, 0.015, 0.005, 0.0000]::numeric[] AS out_p,
        ARRAY['openai','openai','anthropic','google','ollama']::text[] AS provs
),
gen AS (
    SELECT
        g AS row_id,
        p.models,
        p.in_p,
        p.out_p,
        p.provs,
        floor(random() * 5)::int + 1 AS midx,
        floor(150 + random() * 900)::int  AS input_tok,
        floor(80 + random() * 1500)::int  AS output_tok,
        CASE
            WHEN random() < 0.30 THEN 1
            WHEN random() < 0.70 THEN 2
            ELSE 3
        END AS tier,
        CASE
            WHEN random() < 0.92 THEN 'success'
            WHEN random() < 0.97 THEN 'fallback'
            ELSE 'error'
        END AS st,
        random() < 0.35 AS hit,
        random() < 0.72 AS use_exact_when_hit,
        random() < 0.28 AS compress_flag,
        NOW() - (random() * INTERVAL '21 days') AS ts,
        floor(220 + random() * 2700)::int AS lat,
        CASE
            WHEN random() < 0.25 THEN 'max_savings'
            WHEN random() < 0.75 THEN 'balanced'
            ELSE 'max_quality'
        END AS policy_at_time
    FROM generate_series(1, 260) AS g, params p
),
priced AS (
    SELECT
        gen.*,
        round((gen.input_tok / 1000.0 * gen.in_p[gen.midx])::numeric, 6) AS cost_in,
        round((gen.output_tok / 1000.0 * gen.out_p[gen.midx])::numeric, 6) AS cost_out
    FROM gen
),
final_cost AS (
    SELECT
        priced.*,
        round((priced.cost_in + priced.cost_out)::numeric, 6) AS cost_total,
        -- baseline: cost if you'd used gpt-4o pricing on the same tokens
        round((priced.input_tok / 1000.0 * 0.005 + priced.output_tok / 1000.0 * 0.015)::numeric, 6) AS cost_baseline,
        CASE
            WHEN priced.tier = 1 THEN round((priced.cost_in + priced.cost_out) * 0.45, 6)
            WHEN priced.tier = 2 THEN round((priced.cost_in + priced.cost_out) * 0.20, 6)
            ELSE 0::numeric
        END AS sav_routing,
        CASE
            WHEN priced.hit THEN priced.cost_in + priced.cost_out
            ELSE 0::numeric
        END AS sav_cache,
        CASE
            WHEN priced.compress_flag AND NOT priced.hit AND priced.st = 'success'
            THEN round(priced.cost_in * 0.18, 6)
            ELSE 0::numeric
        END AS sav_compression
    FROM priced
),
shaped AS (
    SELECT
        fc.*,
        CASE WHEN random() < 0.85 THEN 'chat'::text ELSE 'embeddings'::text END AS endpoint,
        CASE WHEN random() < 0.70 THEN fc.models[fc.midx] ELSE 'gpt-4o-mini'::text END AS model_req,
        CASE
            WHEN fc.hit AND fc.use_exact_when_hit THEN 'exact'::text
            WHEN fc.hit THEN 'semantic'::text
            ELSE NULL::text
        END AS ct,
        CASE
            WHEN fc.hit AND fc.use_exact_when_hit THEN 1.0000
            WHEN fc.hit THEN round((0.95 + random() * 0.045)::numeric, 4)
            ELSE NULL::numeric
        END AS sim,
        (fc.compress_flag AND NOT fc.hit AND fc.st = 'success') AS compress_applied,
        CASE
            WHEN fc.compress_flag AND NOT fc.hit AND fc.st = 'success'
            THEN floor(fc.input_tok * (1.30 + random() * 0.20))::int
            ELSE NULL::int
        END AS comp_before,
        CASE
            WHEN fc.compress_flag AND NOT fc.hit AND fc.st = 'success'
            THEN floor(fc.input_tok * (0.55 + random() * 0.15))::int
            ELSE NULL::int
        END AS comp_after,
        CASE
            WHEN fc.policy_at_time = 'max_savings'  THEN 'max_savings policy — cheap tier'
            WHEN fc.policy_at_time = 'max_quality'  THEN 'max_quality policy — premium tier'
            ELSE 'balanced policy and acceptable cost'
        END AS reasoning
    FROM final_cost fc
)
SELECT
    gen_random_uuid(),
    :'API_KEY_UUID'::uuid,
    sh.endpoint,
    sh.model_req,
    sh.models[sh.midx],
    sh.provs[sh.midx],
    sh.st,
    'demo-' || md5(sh.row_id::text)::text,
    sh.input_tok,
    sh.output_tok,
    sh.input_tok + sh.output_tok,
    sh.cost_in,
    sh.cost_out,
    sh.cost_total,
    sh.cost_baseline,
    sh.sav_routing,
    sh.sav_cache,
    sh.sav_compression,
    sh.lat,
    sh.hit,
    sh.ct,
    sh.sim,
    sh.tier,
    sh.reasoning,
    false,
    false,
    sh.compress_applied,
    sh.comp_before,
    sh.comp_after,
    ('203.0.113.' || (10 + (sh.row_id % 240)))::inet,
    'TokenPilotDemo/1.0 (seed)',
    sh.ts
FROM shaped sh;

COMMIT;

-- Quick sanity check:
SELECT
    count(*)                                                                AS total,
    count(DISTINCT date_trunc('day', created_at))                           AS active_days,
    round(sum(cost_total_usd)::numeric, 4)                                  AS total_cost_usd,
    round(sum(savings_routing_usd + savings_cache_usd + savings_compression_usd)::numeric, 4) AS total_savings_usd,
    round(100.0 * avg(CASE WHEN cache_hit THEN 1 ELSE 0 END)::numeric, 2)   AS cache_hit_pct,
    count(DISTINCT model_used)                                              AS distinct_models
FROM requests
WHERE api_key_id = 'badf944f-bda8-4595-bad8-25497ec69b5a'::uuid
  AND created_at >= NOW() - INTERVAL '30 days';
