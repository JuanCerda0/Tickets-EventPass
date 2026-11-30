#!/usr/bin/env python3
"""Verifica emisión idempotente bajo solicitudes simultáneas en Tickets/Swarm."""

import json
import time

from flow_scale_lab import ssm


def main():
    order_id = time.time_ns()
    remote = r'''
import concurrent.futures
import json
from pathlib import Path
from urllib import error, request

order_id = ORDER_ID
env = Path('/opt/eventpass/tickets/.env').read_text().splitlines()
key = next(line.split('=', 1)[1].strip() for line in env
           if line.startswith('INTERNAL_SERVICE_KEY='))
assert len(key) >= 32
payload = json.dumps({'ordenId': order_id, 'usuarioId': 12,
                      'eventoId': 45, 'cantidad': 2}).encode()

def emit(_):
    call = request.Request('http://127.0.0.1:8081/api/v1/interno/emisiones',
                           data=payload, method='POST', headers={
                               'Content-Type': 'application/json',
                               'X-EventPass-Service-Key': key})
    try:
        with request.urlopen(call, timeout=30) as response:
            return response.status, json.load(response)
    except error.HTTPError as exc:
        return exc.code, json.load(exc)

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    results = list(pool.map(emit, range(8)))
statuses = sorted(status for status, _ in results)
bodies = [json.dumps(body, sort_keys=True) for _, body in results]
codes = [ticket['codigo'] for ticket in results[0][1].get('tickets', [])]
if statuses != [200] * 7 + [201] or len(set(bodies)) != 1 or len(codes) != 2:
    raise RuntimeError(f'Emisión concurrente inconsistente: {statuses}, '
                       f'respuestas únicas={len(set(bodies))}, tickets={len(codes)}')
print(json.dumps({'ordenId': order_id, 'statuses': statuses,
                  'respuestasUnicas': len(set(bodies)), 'tickets': len(codes)}))
'''.replace('ORDER_ID', str(order_id))
    output = ssm("python3 - <<'PY'\n" + remote + "\nPY", "EventPass emisión concurrente Tickets")
    result = json.loads(output)
    if result["ordenId"] != order_id:
        raise RuntimeError("La prueba devolvió otro identificador de orden")
    print("Emisión concurrente verificada en PostgreSQL compartido por Swarm")


if __name__ == "__main__":
    main()
