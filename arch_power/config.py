import hashlib
import json
from urllib.parse import urlsplit,parse_qsl
from pathlib import Path
from .db import now


def load_config(path=None):
    if not path:
        return {},None
    path=Path(path).resolve()
    raw=path.read_bytes()
    data=json.loads(raw)
    if not isinstance(data,dict) or not isinstance(data.get('projects',{}),dict):
        raise ValueError('configuration must be an object with a projects mapping')
    def reject_tokens(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if key.casefold() in ('token','github_token','gitlab_token','authorization','private_token'):
                    raise ValueError('API tokens belong in environment variables, not configuration files')
                reject_tokens(item)
        elif isinstance(value,list):
            for item in value:reject_tokens(item)
        elif isinstance(value,str) and value.startswith(('https://','http://')):
            parsed=urlsplit(value)
            if parsed.username or parsed.password or any(k.casefold() in ('token','access_token','private_token','authorization') for k,v in parse_qsl(parsed.query)):
                raise ValueError('credential-bearing URLs are not accepted in configuration')
    reject_tokens(data)
    data['_path']=str(path)
    data['_sha256']=hashlib.sha256(raw).hexdigest()
    return data,path


def config_source(db,config):
    with db:
        return db.execute('INSERT INTO data_sources(kind,location,collected_at,metadata_json) VALUES(?,?,?,?)',
            ('manual_configuration',config.get('_path','manual'),now(),json.dumps(config))).lastrowid
