#!/usr/bin/env python3
"""Protocol v3: one camera, nine explicitly requested views. Standard library only."""
import argparse
import hashlib
import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from fridge_remote_capture import Firebase, ApiError, fields, decode, CAMERA, DEVICE, PROJECT

VERSION = 3
VIEWS = ['top'] + [f'side_{a:03d}' for a in range(0, 360, 45)]
ROOT = Path.home() / 'smart_fridge_worker' / 'sessions'
DRIVE = 'gdrive:smart_fridge_captures/sessions'
PREFIX = f'projects/{PROJECT}/databases/(default)/documents'


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value)


def name(collection, identifier):
    if not valid_id(identifier):
        raise ValueError('Invalid document ID')
    return f'{PREFIX}/{collection}/{identifier}'


def update(doc_name, values, previous=None):
    write = {'update': {'name': doc_name, 'fields': fields(values)},
             'currentDocument': {'exists': False} if previous is None else {'updateTime': previous['updateTime']}}
    if previous is not None:
        write['updateMask'] = {'fieldPaths': list(values)}
    return write


def commit(db, *writes):
    return db.request(':commit', {'writes': list(writes)}, 'POST')


def get(db, collection, identifier):
    name(collection, identifier)
    return db.request(f'/{collection}/{identifier}')


def angle(step):
    return 0 if step == 0 else (step - 1) * 45


def pending(db):
    rows = db.request(':runQuery', {'structuredQuery': {'from': [{'collectionId': 'capture_commands'}], 'where': {'fieldFilter': {'field': {'fieldPath': 'status'}, 'op': 'EQUAL', 'value': {'stringValue': 'pending'}}}}}, 'POST')
    for row in rows:
        doc = row.get('document')
        if doc:
            d = decode(doc)
            if d.get('protocol_version') == VERSION and d.get('owner_uid') == db.uid and d.get('device_id') == DEVICE:
                yield doc


def validate(db, cmd, session):
    c, s = decode(cmd), decode(session)
    sid, step = c.get('session_id'), c.get('step')
    if not valid_id(sid) or type(step) is not int or not 0 <= step < len(VIEWS):
        raise ValueError('Invalid session or step')
    cid = f'{sid}_{step}'
    if cmd['name'] != name('capture_commands', cid) or session['name'] != name('capture_sessions', sid):
        raise ValueError('Document ID mismatch')
    for d in (c, s):
        if d.get('owner_uid') != db.uid or d.get('device_id') != DEVICE or d.get('protocol_version') != VERSION or d.get('status') != 'pending':
            raise ValueError('Owner/device/protocol/status mismatch')
    if s.get('command_id') != cid or s.get('step') != step or s.get('image_count') != step or c.get('views') != VIEWS[step] or c.get('angle') != angle(step):
        raise ValueError('Command/session mismatch')
    return sid, step, cid


def transition(db, cmd, session, status, **extra):
    commit(db, update(cmd['name'], {'status': status, **extra}, cmd), update(session['name'], {'status': status}, session))
    c = decode(cmd)
    return get(db, 'capture_commands', cmd['name'].rsplit('/', 1)[-1]), get(db, 'capture_sessions', c['session_id'])


def capture(camera, photo):
    photo.parent.mkdir(parents=True, exist_ok=True)
    if photo.exists():
        raise RuntimeError('Local image exists; refusing overwrite')
    subprocess.run(['fswebcam', '-d', camera, '-r', '3264x2448', '-p', 'MJPEG', '-S', '20', '--no-banner', str(photo)], check=True, timeout=90)
    data = photo.read_bytes()
    if len(data) < 4 or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise RuntimeError('Invalid JPEG')
    return data


def upload(photo, remote, data):
    subprocess.run(['rclone', 'copyto', str(photo), remote, '--progress', '--immutable'], check=True, timeout=300)
    info = json.loads(subprocess.check_output(['rclone', 'lsjson', '--stat', '--hash', remote], timeout=90))
    if info.get('Size') != len(data):
        raise RuntimeError('Remote size mismatch')
    md5 = (info.get('Hashes') or {}).get('MD5')
    if md5 and md5.lower() != hashlib.md5(data).hexdigest():
        raise RuntimeError('Remote MD5 mismatch')


def process(db, cmd, camera):
    c = decode(cmd)
    try:
        session = get(db, 'capture_sessions', c.get('session_id'))
        sid, step, cid = validate(db, cmd, session)
    except (ApiError, ValueError) as exc:
        print('[SKIP]', exc, flush=True)
        return
    try:
        cmd, session = transition(db, cmd, session, 'capturing')
    except ApiError as exc:
        print('[CLAIM UNCERTAIN] Inspect Firestore:', exc, flush=True)
        return
    photo = ROOT / sid / f'{sid}_{VIEWS[step]}.jpg'
    remote = f'{DRIVE}/{sid}/{photo.name}'
    try:
        data = capture(camera, photo)
        cmd, session = transition(db, cmd, session, 'uploading')
        upload(photo, remote, data)
    except Exception as exc:
        message = str(exc)[:200] if isinstance(exc, RuntimeError) else type(exc).__name__
        print('[FAIL]', message, flush=True)
        try:
            commit(db, update(cmd['name'], {'status': 'failed', 'error': message}, cmd), update(session['name'], {'status': 'failed', 'error': message}, session))
        except ApiError:
            print('Failure state uncertain; inspect Firestore before retrying.', flush=True)
        return
    count = step + 1
    try:
        commit(db, update(cmd['name'], {'status': 'completed', 'drive_path': remote, 'image_count': 1, 'file_size': len(data), 'error': ''}, cmd), update(session['name'], {'status': 'ready_for_inference' if count == 9 else 'waiting_angle', 'step': count, 'image_count': count, 'error': ''}, session))
        print(f'[SUCCESS] {count}/9 {remote}', flush=True)
    except ApiError as exc:
        print('[FINAL STATE UNCERTAIN] Inspect Firestore and Drive:', exc, flush=True)


def worker(db, camera):
    if not Path(camera).exists():
        raise RuntimeError('Camera device missing')
    print('[READY] Protocol v3: nine views; one camera', flush=True)
    while True:
        try:
            for cmd in pending(db):
                process(db, cmd, camera)
        except ApiError as exc:
            print('[FIREBASE]', exc, flush=True)
        time.sleep(5)


def sender(db, sid=None):
    if sid is None:
        sid = uuid.uuid4().hex
        print('Session ID:', sid, flush=True)
        commit(db, update(name('capture_sessions', sid), {'owner_uid': db.uid, 'device_id': DEVICE, 'protocol_version': VERSION, 'item_id': 'terminal_test', 'item_name': 'terminal_test', 'mode': 'T0', 'step': 0, 'image_count': 0, 'status': 'waiting_angle', 'error': ''}))
    print('Session ID:', sid, flush=True)
    while True:
        session = get(db, 'capture_sessions', sid)
        s = decode(session)
        if s.get('owner_uid') != db.uid or s.get('device_id') != DEVICE or s.get('protocol_version') != VERSION or s.get('item_id') != 'terminal_test':
            raise RuntimeError('Not this terminal test session')
        step = s['step']
        if s['status'] == 'ready_for_inference' and step == 9 and s['image_count'] == 9:
            print('[DONE] 9 uploads completed:', DRIVE + '/' + sid, flush=True)
            return
        if s['status'] == 'failed':
            print('[FAIL]', s.get('error'), 'Start a new session after inspection.', flush=True)
            return
        if s['status'] == 'waiting_angle':
            if type(step) is not int or not 0 <= step < 9 or s['image_count'] != step:
                raise RuntimeError('Invalid step/count')
            instruction = 'TOP: camera above, plate at 0 degrees' if step == 0 else ('SIDE 0: move camera to side, keep plate at 0 degrees' if step == 1 else f'SIDE {angle(step)}: rotate plate, keep camera fixed')
            print(f'{step+1}/9 {instruction}', flush=True)
            if input('Type y when ready (anything else stops): ').strip().lower() != 'y':
                return
            cid = f'{sid}_{step}'
            commit(db, update(name('capture_commands', cid), {'owner_uid': db.uid, 'device_id': DEVICE, 'protocol_version': VERSION, 'session_id': sid, 'step': step, 'angle': angle(step), 'views': VIEWS[step], 'status': 'pending'}), update(session['name'], {'status': 'pending', 'command_id': cid}, session))
        elif s['status'] not in ('pending', 'capturing', 'uploading'):
            raise RuntimeError('Unexpected session status')
        deadline = time.monotonic() + 540
        while time.monotonic() < deadline:
            d = decode(get(db, 'capture_sessions', sid))
            print(f"Status: {d['status']} ({d['image_count']}/9)", flush=True)
            if d['status'] in ('waiting_angle', 'ready_for_inference', 'failed'):
                break
            time.sleep(5)
        else:
            print('Timed out. Resume with --session ID after checking worker; do not resend.', flush=True)
            return


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['worker', 'send'])
    parser.add_argument('--camera', default=CAMERA)
    parser.add_argument('--session')
    args = parser.parse_args()
    try:
        db = Firebase()
        print('[PASS] Firebase Authentication', flush=True)
        if args.mode == 'worker':
            worker(db, args.camera)
        else:
            sender(db, args.session)
    except KeyboardInterrupt:
        print('\nStopped; inspect in-progress commands before restarting.')
    except (ApiError, RuntimeError, ValueError) as exc:
        print('[FAIL]', exc)
        raise SystemExit(1)

if __name__ == '__main__':
    main()
