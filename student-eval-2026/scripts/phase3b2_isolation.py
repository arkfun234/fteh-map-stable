"""Explicitly approved, single-use job submission primitive. No CLI or client creation."""
import json
from pathlib import Path

ORDER = ('retrieve_AB', 'preview_AB', 'generate_A', 'generate_B', 'retrieve_C', 'preview_C', 'generate_C')

def submit_once(client, bundle, name, parameters, directory, *, approved=False):
    if approved is not True:
        raise PermissionError('Separate user approval required')
    directory = Path(directory).resolve()
    allowed = Path(__file__).resolve().parents[2] / '_temp'
    if not directory.is_relative_to(allowed.resolve()):
        raise ValueError('Evidence must stay in ignored workspace directory')
    if name not in ORDER:
        raise ValueError('Unknown job')
    # Each predecessor needs explicit acceptance after inspecting its result.
    for previous in ORDER[:ORDER.index(name)]:
        receipt = directory / (previous + '.accepted.json')
        if not receipt.is_file() or json.loads(receipt.read_text()) != {'accepted': True}:
            raise RuntimeError('Predecessor not accepted; stop')
    from phase3a_prepare import verify_prepared_sources
    verify_prepared_sources(bundle['manifest'])
    item = bundle['artifacts'][name]
    import hashlib
    if hashlib.sha256(item['sql'].encode()).hexdigest() != bundle['manifest']['artifacts'][name]['sql_sha256']:
        raise ValueError('SQL changed')
    from google.cloud import bigquery
    config = bigquery.QueryJobConfig(query_parameters=parameters, use_legacy_sql=False,
                                    maximum_bytes_billed=1000000000)
    directory.mkdir(parents=True, exist_ok=True)
    # Claim before network; failures/uncertain submission remain consumed across restarts.
    with (directory / (name + '.claimed')).open('x') as file:
        file.write('Submission consumed; never automatically retry')
    job = client.query(item['sql'], job_config=config, location='US',
                       job_id='psych_v11_' + directory.name + '_' + name,
                       retry=None, job_retry=None, timeout=60)
    return job.result(retry=None, job_retry=None, timeout=300)
