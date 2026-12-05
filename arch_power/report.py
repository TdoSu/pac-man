import json
from pathlib import Path


def safe_json(value):
    # Prevent script closing tags and JS line separators in untrusted package metadata.
    return (json.dumps(value, ensure_ascii=False, allow_nan=False).replace("&", "\\u0026")
            .replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def write_report(output, data):
    template = Path(__file__).with_name("web").joinpath("report.html").read_text()
    html = template.replace("/*REPORT_DATA*/null", safe_json(intern_data(data) if data.get("people_analysis") else data))
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    return output


def render(output, snapshot, packages, dependencies, analysis, failures=(),view=None):
    summary = analysis["summary"]
    rows = []
    for name, values in analysis["scores"].items():
        raw = values["raw"]
        affected = raw["indirect_reverse"]
        rows.append(dict(name=name, normalized=values["normalized"], related=raw["direct_reverse"],
                         impact=dict(direct=raw["direct_reverse"], indirect=affected,
                                     coverage=(affected+1)/summary["included"] if summary["included"] else 0,
                                     explanation=f"范围 =（自身 1 个 + 反向可达 {affected} 个）/ 纳入分析 {summary['included']} 个；反向可达数量包含直接反向依赖，排除自身。")))
    data = dict(demo=False, installed=summary["installed"], people=None, rows=rows,
                weights={k:round(v*100) for k,v in analysis["config"]["weights"].items()},
                provenance=f"快照 #{snapshot['id']} · {snapshot['collected_at']} · 官方缓存元数据匹配 {summary['included']} 个 / 来源未确认 {summary['excluded']} 个 · 依赖边 {summary['edges']} 条 · 未解析 {summary['unresolved']} 条 · 多 provider {summary['ambiguous']} 条。指标按 raw/max 归一化，权重除以权重总和；全零时得分为 0。界面“直接依赖”指直接反向依赖，“间接依赖”包含全部反向可达包。PageRank 的个性化参数固定为 CLI 本次分析配置。官方缓存匹配依赖本地缓存可信，不是密码学来源证明。")
    people=analysis.get('people_analysis')
    if people:
        if view and view!='packages' and view not in people['boards']:
            raise ValueError('historical analysis lacks this view; run analyze to create a new layered analysis')
        data['people_analysis']=people
        data['people']=people['coverage']['recognized_people']
        data['default_view']=view or ('mixed' if 'mixed' in people['boards'] else 'upstream_contributor' if people['boards']['upstream_contributor'][people['default_allocation']]['rows'] else 'arch_maintainer')
        data['provenance']='真实采集数据；当前远程人物信息与本地已安装版本分开保存。人物榜分数表示本榜体系内的系统权重占比；各角色榜不能相加。commit 数量只是分配代理，不代表真实贡献价值。'+data['provenance']
    return write_report(output, data)


def render_demo(output):
    """Explicitly fictional data, isolated from SQLite and never used as collected facts."""
    counts = {"A":93, "B":12, "C":37, "D":4, "E":62}
    values = {
        "A":(.30,.175,.30,140),
        "B":(.90,(.8245-.15*12/93-.2*.90-.35)/.30,1,846),
        "C":(.55,.65,(.5925-.15*37/93-.2*.55-.3*.65)/.35,622),
        "D":(1,1,(.711-.15*4/93-.2-.3)/.35,513),
        "E":(.40,.35,.48,261),
    }
    rows = []
    for key,(direct,indirect,pagerank,affected) in values.items():
        count=counts[key]
        rows.append(dict(name=f"Developer {key}",related=count,
                         normalized=dict(package_count=count/93,direct_reverse=direct,
                                         indirect_reverse=indirect,pagerank=pagerank),
                         impact=dict(direct=count,indirect=affected,coverage=(count+affected)/1482,
                                     explanation=f"演示范围 =（直接关联 {count} 个 + 额外间接受影响 {affected} 个）/ 模拟安装 1,482 个。所有数值均为虚构，计数彼此去重。")))
    return write_report(output,dict(demo=True,installed=1482,people=3291,rows=rows,
                                   weights=dict(package_count=15,direct_reverse=20,indirect_reverse=30,pagerank=35)))


def intern_data(data):
    """Deduplicate repeated evidence/rows across independent strategies; plain JSON, no libraries."""
    pool=[];indices={}
    def encode(value):
        if isinstance(value,dict):
            entry=['object',[[key,encode(item)] for key,item in value.items()]]
        elif isinstance(value,list) or isinstance(value,tuple):
            entry=['array',[encode(item) for item in value]]
        elif isinstance(value,str) and len(value)>80:
            entry=['string',value]
        else:return value
        key=json.dumps(entry,ensure_ascii=False,separators=(',',':'))
        if key not in indices:
            indices[key]=len(pool);pool.append(entry)
        return {'ref':indices[key]}
    root=encode(data)
    return dict(format='arch-power-shared-json-v1',root=root,pool=pool)
