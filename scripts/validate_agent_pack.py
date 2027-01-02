from pathlib import Path
import json, re, sys
root=Path(__file__).resolve().parents[1]
manifest=json.loads((root/'config/engineering-agents.json').read_text(encoding='utf-8'))
assert manifest['scope']=='engineering-only'
agent_files=list((root/'.claude/agents').glob('*.md'))
assert len(agent_files)==manifest['agent_count'], (len(agent_files),manifest['agent_count'])
names=set()
agent_frontmatter={}
for p in agent_files:
    t=p.read_text(encoding='utf-8')
    assert t.startswith('---\n'), p
    fm=t.split('---',2)[1]
    m=re.search(r'^name:\s*(.+)$',fm,re.M)
    d=re.search(r'^description:\s*(.+)$',fm,re.M)
    assert m and d,p
    name=m.group(1).strip()
    names.add(name)
    assert p.stem==name, (p, name)
    agent_frontmatter[name]=fm
assert len(names)==len(agent_files)
assert 'aerora-cto' in names
manifest_names={a['name'] for a in manifest['agents']}
assert names==manifest_names, (names-manifest_names, manifest_names-names)
skill_dirs={p.name for p in (root/'.claude/skills').iterdir() if p.is_dir()}
assert all((root/'.claude/skills'/d/'SKILL.md').exists() for d in skill_dirs)
for agent in manifest['agents']:
    assert set(agent.get('skills', [])) <= skill_dirs, (agent['name'], set(agent.get('skills', []))-skill_dirs)
    tools_block=re.search(r'^tools:\s*\n((?:^[ \t]+.*\n)*)', agent_frontmatter[agent['name']], re.M)
    can_spawn=bool(tools_block and re.search(r'^\s*-\s*Agent\s*$', tools_block.group(1), re.M))
    assert (can_spawn == (agent['name']=='aerora-cto')), agent['name']
server=(root/'src/aerora/agent_server.py').read_text(encoding='utf-8')
server_tools=set(re.findall(r'@server\.tool\(\)\s+def\s+(\w+)\s*\(', server))
for name,fm in agent_frontmatter.items():
    for tool in re.findall(r'mcp__aerora__(\w+)', fm):
        assert tool in server_tools, (name, tool)
specialist_task_tools={"engineeringos_claim_task", "engineeringos_heartbeat_task", "engineeringos_report_task_event", "engineeringos_attach_task_evidence"}
cto_tools=set(re.findall(r'mcp__aerora__(\w+)', agent_frontmatter['aerora-cto']))
steering={"engineeringos_create_task", "engineeringos_assign_review", "engineeringos_steer_task", "engineeringos_recommend_release"}
assert steering <= cto_tools, steering-cto_tools
assert not (specialist_task_tools & cto_tools), "The shared CTO identity must not receive specialist mutation tools"
for name in names - {"aerora-cto"}:
    specialist_tools=set(re.findall(r'mcp__aerora__(\w+)', agent_frontmatter[name]))
    assert specialist_task_tools <= specialist_tools, (name, specialist_task_tools-specialist_tools)
    assert not (steering & specialist_tools), (name, "only the CTO may delegate and steer")
    assert ("engineeringos_submit_review" in specialist_tools) == (name == "independent-verifier"), name
# Workflow templates and gates must name real agents, connectors and earlier steps.
workflows=json.loads((root/'config/engineering-workflows.json').read_text(encoding='utf-8'))['workflows']
connectors=set(json.loads((root/'config/connectors.json').read_text(encoding='utf-8')))|{'aerora'}
assert len({w['id'] for w in workflows})==len(workflows)
for w in workflows:
    seen=set()
    for s in w['steps']:
        assert s['agent'] in names-{'aerora-cto'}, (w['id'], s['agent'])
        assert {t.split(':')[0] for t in s['tools']} <= connectors, (w['id'], s['id'], s['tools'])
        assert set(s.get('depends_on', [])) <= seen and s['id'] not in seen, (w['id'], s['id'])
        assert s['risk'] in ('read','write','critical') and s['outputs'] and s['verification'] and s['rollback'], (w['id'], s['id'])
        seen.add(s['id'])
gates=json.loads((root/'config/engineering-gates.json').read_text(encoding='utf-8'))['gates']
for g in gates:
    assert set(g.get('agents_any', [])) <= names, g['id']
for p in (root/'config').glob('*.json'):
    json.loads(p.read_text(encoding='utf-8'))
json.loads((root/'.claude/settings.engineering.fragment.json').read_text(encoding='utf-8'))
if (root/'.claude/settings.json').exists():
    json.loads((root/'.claude/settings.json').read_text(encoding='utf-8-sig'))
print(f"OK: {len(agent_files)} agent definitions, {len(skill_dirs)} skills, {len(workflows)} workflows, {len(gates)} gates, CTO-only spawning, MCP names match server source, JSON configuration valid.")
