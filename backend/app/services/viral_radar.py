from __future__ import annotations
import asyncio, math, sqlite3
from datetime import datetime, timezone, timedelta
from typing import Any
import httpx

API = "https://www.googleapis.com/youtube/v3"

def _now(): return datetime.now(timezone.utc).isoformat()
def _score(v: dict[str, Any]) -> float:
    age=max((datetime.now(timezone.utc)-datetime.fromisoformat(v['published_at'].replace('Z','+00:00'))).total_seconds()/3600,1)
    views=float(v.get('view_count',0)); likes=float(v.get('like_count',0)); comments=float(v.get('comment_count',0))
    return round(.7*(views/age)+.2*((likes+4*comments)/max(views,1))*100000+.1*(1/(age+1))*100,3)

def init(conn: sqlite3.Connection):
    conn.executescript('''CREATE TABLE IF NOT EXISTS viral_radars (id TEXT PRIMARY KEY,name TEXT NOT NULL,data_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS viral_videos (radar_id TEXT NOT NULL,video_id TEXT NOT NULL,data_json TEXT NOT NULL,is_bookmarked INTEGER NOT NULL DEFAULT 0,is_dismissed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(radar_id,video_id)); CREATE TABLE IF NOT EXISTS viral_snapshots (radar_id TEXT NOT NULL,video_id TEXT NOT NULL,captured_at TEXT NOT NULL,view_count INTEGER NOT NULL,like_count INTEGER NOT NULL,comment_count INTEGER NOT NULL);''')

def create_radar(conn, radar: dict):
    import json, uuid
    if conn.execute("SELECT count(*) FROM viral_radars").fetchone()[0] >= 5: raise ValueError('Maximum 5 active radars.')
    rid=uuid.uuid4().hex
    now=_now(); conn.execute('INSERT INTO viral_radars VALUES (?,?,?,?,?)',(rid,radar.get('name','Podcast Indonesia'),json.dumps(radar),now,now)); conn.commit(); return rid

def list_radars(conn):
    import json
    return [{'id':r[0],**json.loads(r[1])} for r in conn.execute('SELECT id,data_json FROM viral_radars ORDER BY created_at DESC')]

DAILY_QUOTA=4000
_quota_used=0
_quota_day=''
def consume_quota(units: int):
    global _quota_used,_quota_day
    day=datetime.now(timezone.utc).date().isoformat()
    if day != _quota_day: _quota_day,_quota_used=day,0
    if _quota_used + units > DAILY_QUOTA: raise RuntimeError('YouTube quota guard: daily request budget exceeded.')
    _quota_used += units
async def refresh(conn, radar_id: str, api_key: str):
    import json
    row=conn.execute('SELECT data_json FROM viral_radars WHERE id=?',(radar_id,)).fetchone()

    if not row: raise ValueError('Radar not found')
    radar=json.loads(row[0]); src=radar.get('sources',{}); filt=radar.get('filters',{})
    keywords=src.get('keywords',[])[:10]; results=[]; consume_quota(100*len(keywords)+1)
    async with httpx.AsyncClient(timeout=20) as client:
      for keyword in keywords:
        params={'part':'snippet','q':keyword,'type':'video','regionCode':src.get('region_code','ID'),'relevanceLanguage':src.get('language_code','id'),'publishedAfter':(datetime.now(timezone.utc)-timedelta(hours=filt.get('published_within_hours',168))).isoformat(),'maxResults':50,'key':api_key}
        for attempt in range(3):
          try:
            r=await client.get(f'{API}/search',params=params); r.raise_for_status(); results += r.json().get('items',[]); break
          except Exception:
            if attempt==2: raise
            await asyncio.sleep(2**attempt)
      ids=list(dict.fromkeys(x['id']['videoId'] for x in results))[:50]
      if not ids: return []
      r=await client.get(f'{API}/videos',params={'part':'snippet,statistics,contentDetails','id':','.join(ids),'key':api_key}); r.raise_for_status()
    out=[]
    for item in r.json().get('items',[]):
      s=item['snippet']; st=item.get('statistics',{}); v={'video_id':item['id'],'youtube_url':f"https://www.youtube.com/watch?v={item['id']}",'title':s.get('title',''),'description':s.get('description',''),'channel_id':s.get('channelId',''),'channel_title':s.get('channelTitle',''),'thumbnail_url':s.get('thumbnails',{}).get('high',{}).get('url'),'published_at':s.get('publishedAt'),'view_count':int(st.get('viewCount',0)),'like_count':int(st.get('likeCount',0)),'comment_count':int(st.get('commentCount',0))}
      v['momentum_score']=_score(v); payload=json.dumps(v); conn.execute('INSERT OR REPLACE INTO viral_videos(radar_id,video_id,data_json,is_bookmarked,is_dismissed) VALUES(?,?,?,COALESCE((SELECT is_bookmarked FROM viral_videos WHERE radar_id=? AND video_id=?),0),COALESCE((SELECT is_dismissed FROM viral_videos WHERE radar_id=? AND video_id=?),0))',(radar_id,item['id'],payload,radar_id,item['id'],radar_id,item['id'])); conn.execute('INSERT INTO viral_snapshots VALUES(?,?,?,?,?,?)',(radar_id,item['id'],_now(),v['view_count'],v['like_count'],v['comment_count'])); out.append(v)
    conn.commit(); return out
def persist_candidates(conn, radar_id, candidates):
    import json
    for v in candidates[:50]:
        v = dict(v); v['momentum_score'] = _score(v)
        conn.execute('INSERT OR REPLACE INTO viral_videos(radar_id,video_id,data_json,is_bookmarked,is_dismissed) VALUES(?,?,?,COALESCE((SELECT is_bookmarked FROM viral_videos WHERE radar_id=? AND video_id=?),0),0)',(radar_id,v['video_id'],json.dumps(v),radar_id,v['video_id']))
        conn.execute('INSERT INTO viral_snapshots VALUES(?,?,?,?,?,?)',(radar_id,v['video_id'],_now(),int(v.get('view_count',0)),int(v.get('like_count',0)),int(v.get('comment_count',0))))
    conn.commit()
    import json
    rows=conn.execute('SELECT data_json,is_bookmarked,is_dismissed FROM viral_videos WHERE radar_id=? AND is_dismissed=0',(radar_id,)).fetchall()
    out=[]
    for r in rows:
        v=json.loads(r[0]); v['is_bookmarked']=bool(r[1]); v['is_dismissed']=bool(r[2]); out.append(v)
    return sorted(out,key=lambda v: v.get({'newest':'published_at','views':'view_count'}.get(sort,'momentum_score'),0),reverse=True)
def set_flag(conn, radar_id, video_id, field, value):
    if field not in ('is_bookmarked','is_dismissed'): raise ValueError('Invalid flag')
    conn.execute(f'UPDATE viral_videos SET {field}=? WHERE radar_id=? AND video_id=?',(int(value),radar_id,video_id)); conn.commit()
def delete_history(conn, radar_id):
    conn.execute('DELETE FROM viral_snapshots WHERE radar_id=?',(radar_id,)); conn.commit()
