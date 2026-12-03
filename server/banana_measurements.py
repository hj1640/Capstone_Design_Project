"""Store Visual Hull measurements for explicitly paired banana items."""
import hashlib
import json
import math
import re
import secrets
import uuid

from dev_api import ApiError, fields


class BananaMeasurements:
    def __init__(self, connect):
        self.connect = connect
        with connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS banana_measurements (
                owner TEXT NOT NULL, item_id TEXT NOT NULL, pair_hash TEXT UNIQUE NOT NULL,
                fruit_count INTEGER NOT NULL, sequence INTEGER NOT NULL DEFAULT 0,
                payload TEXT, receipt TEXT, PRIMARY KEY (owner, item_id))''')

    def pair(self, owner, item_id, body):
        fields(body, ('fruitCount',))
        count = body['fruitCount']
        if type(count) is not int or count not in (1, 2):
            raise ApiError(422, 'INVALID_FRUIT_COUNT')
        code = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('''INSERT INTO banana_measurements(owner,item_id,pair_hash,fruit_count)
                VALUES(?,?,?,?) ON CONFLICT(owner,item_id) DO UPDATE SET
                pair_hash=excluded.pair_hash, fruit_count=excluded.fruit_count,
                sequence=0, payload=NULL, receipt=NULL''',
                (owner, item_id, hashlib.sha256(code.encode()).hexdigest(), count))
        return {'pairCode': code}

    def latest(self, owner, item_id):
        with self.connect() as db:
            row = db.execute('SELECT receipt FROM banana_measurements WHERE owner=? AND item_id=?',
                             (owner, item_id)).fetchone()
        return {'paired': row is not None, 'measurement': json.loads(row['receipt']) if row and row['receipt'] else None}

    def submit(self, code, body):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', code):
            raise ApiError(401, 'INVALID_PAIR_CODE')
        fields(body, ('sequence', 'fruits'))
        sequence, fruits = body['sequence'], body['fruits']
        if type(sequence) is not int or not 1 <= sequence <= 1_000_000 or not isinstance(fruits, list):
            raise ApiError(422, 'INVALID_MEASUREMENT')

        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            key = hashlib.sha256(code.encode()).hexdigest()
            row = db.execute('SELECT * FROM banana_measurements WHERE pair_hash=?', (key,)).fetchone()
            if not row:
                raise ApiError(401, 'INVALID_PAIR_CODE')
            if len(fruits) != row['fruit_count']:
                raise ApiError(422, 'FRUIT_COUNT_MISMATCH')

            amounts = {}
            for fruit in fruits:
                fields(fruit, ('id', 'wholeCm3', 'remainingCm3'))
                fruit_id, whole, remaining = fruit['id'], fruit['wholeCm3'], fruit['remainingCm3']
                if not isinstance(fruit_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', fruit_id) or fruit_id in amounts:
                    raise ApiError(422, 'INVALID_FRUIT_ID')
                if not all(type(v) in (int, float) and 0 <= v <= 1_000_000 and math.isfinite(v)
                           for v in (whole, remaining)) or not whole or remaining > whole:
                    raise ApiError(422, 'INVALID_VOLUME')
                amounts[fruit_id] = [float(whole), float(remaining)]

            payload = json.dumps(amounts, sort_keys=True)
            if sequence == row['sequence'] and payload == row['payload']:
                return json.loads(row['receipt'])
            if sequence <= row['sequence']:
                raise ApiError(409, 'MEASUREMENT_OUT_OF_ORDER')
            if row['payload']:
                previous = json.loads(row['payload'])
                if {k: v[0] for k, v in previous.items()} != {k: v[0] for k, v in amounts.items()}:
                    raise ApiError(422, 'BASELINE_CHANGED')

            parts = [remaining / whole for _, (whole, remaining) in sorted(amounts.items())]
            receipt = {
                'id': str(uuid.uuid4()),
                'parts': parts,
                'fruitCount': row['fruit_count'],
            }
            db.execute('UPDATE banana_measurements SET sequence=?, payload=?, receipt=? WHERE pair_hash=?',
                       (sequence, payload, json.dumps(receipt), key))
            return receipt
