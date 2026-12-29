import sqlite3
from app.services.viral_radar import init, persist_candidates, list_videos

def test_persist_candidates_scores_and_snapshots():
    c=sqlite3.connect(':memory:'); init(c)
    c.execute("INSERT INTO viral_radars VALUES ('r','R','{}','now','now')")
    persist_candidates(c,'r',[{'video_id':'v','published_at':'2026-12-29T00:00:00+00:00','view_count':1000,'like_count':10,'comment_count':2}])
    row=list_videos(c,'r')[0]
    assert row['momentum_score'] > 0
    assert c.execute('SELECT count(*) FROM viral_snapshots').fetchone()[0] == 1
