# PLEBench judge / egress handoff — open work

## Goal
Finish configuring the judge (verifier) path so judge tasks can reach the
model proxy, and verify it end to end. Current config in flight:
MODEL_PROXY_URL=http://ple-litellm:4000 (was http://host.docker.internal:4000/v1).

## Confirmed facts
- Containers/networks:
  - plebench-serve-... : on plebench-net-... only (alias `serve`, 172.21.0.1)
  - plebench-egress-...: on plebench-net (alias `egress`, 172.21.0.2) AND
    plebench-serve-egress
  - ple-litellm is on plebench-serve-egress at 172.19.0.2:4000
- From the egress container: `ple-litellm:4000` resolves and connects
  (172.19.0.2:4000).
- From the serve container: `ple-litellm` does NOT resolve (serve is not on
  plebench-serve-egress).
- Serve container env still has the old
  MODEL_BASE_URL=http://host.docker.internal:4000/v1,
  MODEL_NAME=gemma-4-26b, MODEL_API=google-cloud/gemma-4-26b.
- New env design: MODEL_PROXY_URL=http://ple-litellm:4000, MODEL_PROXY_KEY=...,
  NODE_USE_ENV_PROXY=1, ALL_PROXY/http(s)_proxy=http://egress:3128.
- kit/check.py: exceptions = [host:port] parsed from MODEL_PROXY_URL via
  model_endpoint(); with the new URL that is ["ple-litellm:4000"].
- eval/run.py:
  - judge_in_containers(): judge host comes from MODEL_PROXY_URL; a
    `this_machine` / 127.0.0.1 host is rewritten to Docker's bridge gateway
    (172.17.0.1) for verifier containers on Linux.
  - allowlisted(): writes `network_mode = "allowlist"` and
    `allowed_hosts = [judge_host]` into [verifier] and [verifier.environment].
  - stage_for_run(): asserts the rewrite landed in task.toml.
  - With MODEL_PROXY_URL=http://ple-litellm:4000, host is "ple-litellm" (no
    rewrite), so verifier containers are allowlisted to "ple-litellm" and must
    resolve it themselves.
- Harbor egress control (harbor 0.20 docker env):
  - Sidecar runs /bin/gost with gost.yaml + allowlist.txt and an nftables
    ruleset named `gost_egress`; ready file
    /tmp/harbor-docker-egress-control-sidecar.ready.
  - Initial policy from NetworkPolicy.allowed_hosts via
    EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS; later phases run
    `docker compose exec <sidecar> network-policy allow <hosts>`
    (_apply_network_policy).
  - Files live at:
    .../.cache/uv/archive-v0/QxegCwflKl1-TSrd/harbor/environments/docker/harbor-docker-egress-control-sidecar/
    (gost.yaml, allowlist.txt, entrypoint.sh, bin/network-policy)
  - Known Harbor 0.20 defect: sidecar drops connections whose HTTP response
    headers take >15 s (cuts long judge calls). Kit works around it in
    kit/harbor_docker.py (KitDockerEnvironment) by mounting
    compose/docker-compose-egress-gost.yaml and compose/egress-gost.yaml via
    PLEBENCH_EGRESS_GOST_CONFIG.

## Open questions (in order)
1. Does the sidecar allowlist/gost accept `host:port` entries, and does gost
   resolve allowed hostnames for containers? Need to read gost.yaml,
   allowlist.txt and bin/network-policy.
2. Does the serve container's model traffic traverse the egress proxy (so its
   inability to resolve ple-litellm is harmless), or does MODEL_BASE_URL need
   to be reachable from serve directly? Trace the path serve -> model endpoint
   under MODEL_PROXY_URL=http://ple-litellm:4000.
3. If MODEL_PROXY_URL were kept at host.docker.internal/127.0.0.1, verifier
   containers get 172.17.0.1:4000, where nothing listens (litellm published on
   127.0.0.1:4000 only) — judge_reach_problem would fail. Confirm this is why
   the URL was moved to ple-litellm.
4. No end-to-end verification run of a judge task under allowlist with the new
   config has been done yet.

## Next steps
1. Read the three sidecar files above; confirm allowlist syntax for
   host:port and DNS behaviour.
2. Run one judge task (rubric/checks-judge) with the new MODEL_PROXY_URL and
   inspect verifier task.toml allowed_hosts + sidecar logs.
3. If ple-litellm is unreachable from verifiers, either put verifiers/egress on
   plebench-serve-egress or keep the bridge-gateway rewrite and publish litellm
   on 0.0.0.0:4000 / add it to the verifier allowlist.

## Session/tooling notes
- The `terminal` tool in this Hermes session currently has a broken PATH
  (`ls: command not found`); prefix commands with
  `export PATH=/run/current-system/sw/bin:$PATH` or it fails with 127.
- `/agents` (root) does not exist; this note lives in the repo's `Agents/`
  folder at
  /home/e/projects/py/Agent-Harness-on-Physical-Engineering-Googles/Agents/.

## Repo state
- /home/e/projects/py/ple: git status shows only the pre-existing .gitignore
  modification; no code changes were made during this stretch.
