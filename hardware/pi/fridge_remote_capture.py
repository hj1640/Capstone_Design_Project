#!/usr/bin/env python3
"""Single-camera integration test. Python standard library only.
Protocol v2 test commands are intentionally separate from the existing v1 app.
"""
import argparse
import hashlib
import json
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from getpass import getpass
from pathlib import Path

PROJECT = 'smart-fridge-capstone-4714a'
DEVICE = 'fridge_01'
COLLECTION = 'capture_commands'
PROTOCOL = 2
CAMERA = '/dev/v4l/by-id/usb-Arducam_Technology_Co.__Ltd._Arducam-219-8MP-HDR_SN0001-video-index0'
ROOT = Path.home() / 'smart_fridge_worker' / 'captures'
DRIVE = 'gdrive:smart_fridge_captures/remote_test'
BASE = f'https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents'

class ApiError(Exception):
    pass

def http(url, data=None, token=None, method=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(), headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get('error', {}).get('message', '')
        except Exception:
            detail = ''
        raise ApiError(f'HTTP {exc.code}: {detail[:240]}') from None
    except (urllib.error.URLError, TimeoutError):
        raise ApiError('Network request failed or timed out') from None

def fields(values):
    return {k: {'integerValue': str(v)} if type(v) is int else {'stringValue': v} for k,v in values.items()}

def decode(doc):
    return {k: int(v['integerValue']) if 'integerValue' in v else v.get('stringValue') for k,v in doc.get('fields', {}).items()}

class Firebase:
    def __init__(self):
        self.key = getpass('Firebase Web API Key: ').strip()
        self.email = input('Firebase Email: ').strip()
        self.password = getpass('Firebase Password: ')
        self.login()
    def login(self):
        result = http('https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?'+urllib.parse.urlencode({'key':self.key}), {'email':self.email,'password':self.password,'returnSecureToken':True})
        self.token = result['idToken']
        self.uid = result['localId']
        self.expires = time.monotonic() + int(result['expiresIn']) - 120
    def request(self, suffix, data=None, method=None):
        if time.monotonic() >= self.expires:
            self.login()
        return http(BASE+suffix, data, self.token, method)
    def create(self, cid):
        return self.request('/'+COLLECTION+'?'+urllib.parse.urlencode({'documentId':cid}), {'fields':fields({'owner_uid':self.uid,'device_id':DEVICE,'protocol_version':PROTOCOL,'mode':'single_test','status':'pending','views':'single'})}, 'POST')
    def get(self, cid):
        return self.request('/'+COLLECTION+'/'+cid)
    def pending(self):
        rows = self.request(':runQuery', {'structuredQuery':{'from':[{'collectionId':COLLECTION}], 'where':{'fieldFilter':{'field':{'fieldPath':'status'},'op':'EQUAL','value':{'stringValue':'pending'}}}}}, 'POST')
        for row in rows:
            doc = row.get('document')
            if not doc:
                continue
            d = decode(doc)
            if d.get('owner_uid') == self.uid and d.get('device_id') == DEVICE and d.get('protocol_version') == PROTOCOL and d.get('mode') == 'single_test' and d.get('views') == 'single':
                yield doc
    def patch(self, doc, **values):
        cid = doc['name'].rsplit('/',1)[-1]
        if not re.fullmatch(r'single_[0-9a-f]{32}', cid):
            raise ValueError('Invalid test command ID')
        params = [('updateMask.fieldPaths', k) for k in values] + [('currentDocument.updateTime',doc['updateTime'])]
        return self.request('/'+COLLECTION+'/'+cid+'?'+urllib.parse.urlencode(params), {'fields':fields(values)}, 'PATCH')

def capture_and_upload(db, doc, camera):
    cid = doc['name'].rsplit('/',1)[-1]
    try:
        doc = db.patch(doc, status='capturing')
    except ApiError as exc:
        print('Claim unsuccessful:', exc, flush=True)
        return
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        photo = ROOT / (cid+'.jpg')
        if photo.exists():
            raise RuntimeError('Local file already exists; refusing overwrite')
        subprocess.run(['fswebcam','-d',camera,'-r','3264x2448','-p','MJPEG','-S','20','--no-banner',str(photo)], check=True, timeout=90)
        size = photo.stat().st_size
        with photo.open('rb') as f:
            start = f.read(2)
            f.seek(-2,2)
            end = f.read(2)
        if size < 4 or start != b'\xff\xd8' or end != b'\xff\xd9':
            raise RuntimeError('Invalid JPEG markers')
        doc = db.patch(doc, status='uploading')
        remote = DRIVE+'/'+photo.name
        subprocess.run(['rclone','copyto',str(photo),remote,'--progress'],check=True,timeout=300)
        info = json.loads(subprocess.check_output(['rclone','lsjson','--stat','--hash',remote],timeout=90))
        if info.get('Size') != size:
            raise RuntimeError('Remote file size mismatch')
        remote_md5 = info.get('Hashes',{}).get('MD5')
        if remote_md5 and remote_md5.lower() != hashlib.md5(photo.read_bytes()).hexdigest():
            raise RuntimeError('Remote MD5 mismatch')
    except Exception as exc:
        # Keep local image for troubleshooting. Never retry a claimed command automatically.
        message = str(exc)[:240] if isinstance(exc, (RuntimeError, ApiError)) else type(exc).__name__
        print('[FAIL]', message, flush=True)
        try:
            db.patch(doc,status='failed',error=message)
        except Exception:
            print('Could not record failure; inspect Firestore before retrying.',flush=True)
        return
    try:
        db.patch(doc,status='completed',image_count=1,drive_path=remote,file_size=size,error='')
        print('[SUCCESS]',remote,flush=True)
    except ApiError as exc:
        print('Upload verified but final status uncertain:',exc,flush=True)
        print('Inspect Firestore and Drive before sending another command.',flush=True)

def worker(db,camera):
    if not Path(camera).exists():
        raise RuntimeError('Camera device missing: '+camera)
    print('[READY] Waiting for single-camera test commands (Ctrl+C to stop)',flush=True)
    while True:
        try:
            for doc in db.pending():
                capture_and_upload(db,doc,camera)
        except ApiError as exc:
            print('[FIREBASE]',exc,flush=True)
        time.sleep(5)

def sender(db):
    cid = 'single_'+uuid.uuid4().hex
    print('Command ID:',cid,flush=True)
    db.create(cid)
    print('[SENT] Waiting for result',flush=True)
    deadline=time.monotonic()+540
    old=None
    while time.monotonic()<deadline:
        d=decode(db.get(cid))
        if d.get('status') != old:
            old=d.get('status')
            print('Status:',old,flush=True)
        if old in ('completed','failed'):
            print('Drive:',d.get('drive_path','-'))
            print('Error:',d.get('error','-'))
            return
        time.sleep(5)
    print('Wait timed out. Command may still be running; inspect Firestore before retrying.')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['worker','send'])
    parser.add_argument('--camera',default=CAMERA)
    args=parser.parse_args()
    try:
        db=Firebase()
        print('[PASS] Firebase Authentication',flush=True)
        if args.mode=='worker':
            worker(db,args.camera)
        else:
            sender(db)
    except KeyboardInterrupt:
        print('\nStopped. An interrupted in-progress command may need manual inspection.')
    except (ApiError,RuntimeError) as exc:
        print('[FAIL]',exc)

if __name__=='__main__':
    main()
