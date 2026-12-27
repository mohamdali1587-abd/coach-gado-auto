#!/usr/bin/env python3
"""Append-only view/like snapshots for the Coach Gado channel.

Reads the channel's uploads from the YouTube Data API and records one row per
video per fixed age bucket (24h, 72h, 7d) when the video is inside that bucket's
capture window. Existing rows are never modified or replaced: the file is
append-only, so every snapshot stays as captured.

Usage: python3 scripts/snapshot_stats.py [--dry-run]
"""
import csv, datetime, json, os, pathlib, sys, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKEN = ROOT / 'token.json'
OUT = ROOT / 'stats' / 'stats-snapshots.csv'
CHANNEL = 'UC8JyNORncyCLGfxxh8ZAksA'
BUCKETS = [(24, 22, 30), (48, 40, 56), (72, 64, 86), (168, 158, 182)]  # (bucket hours, min age, max age)
FIELDS = ['captured_at_utc', 'video_id', 'bucket_hours', 'age_hours', 'published_at_utc',
          'views', 'likes', 'comments', 'duration_s', 'privacy', 'title']


def access_token():
    t = json.load(open(TOKEN))
    body = urllib.parse.urlencode({
        'client_id': t['client_id'], 'client_secret': t['client_secret'],
        'refresh_token': t['refresh_token'], 'grant_type': 'refresh_token'}).encode()
    return json.load(urllib.request.urlopen('https://oauth2.googleapis.com/token', body))['access_token']


def get(url, at):
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + at})
    return json.load(urllib.request.urlopen(req))


def iso_seconds(s):
    m = s.replace('PT', '')
    total, num = 0, ''
    for ch in m:
        if ch.isdigit():
            num += ch
        elif ch == 'M':
            total += int(num or 0) * 60
            num = ''
        elif ch == 'S':
            total += int(num or 0)
            num = ''
    return total


def main():
    dry = '--dry-run' in sys.argv
    at = access_token()
    now = datetime.datetime.now(datetime.timezone.utc)
    ch = get(f'https://www.googleapis.com/youtube/v3/channels?part=contentDetails&id={CHANNEL}', at)
    pl = ch['items'][0]['contentDetails']['relatedPlaylists']['uploads']
    ids, tok = [], ''
    while True:
        url = f'https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&maxResults=50&playlistId={pl}'
        if tok:
            url += f'&pageToken={tok}'
        r = get(url, at)
        ids += [i['contentDetails']['videoId'] for i in r['items']]
        tok = r.get('nextPageToken')
        if not tok:
            break

    videos = []
    for i in range(0, len(ids), 50):
        r = get('https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics,status,contentDetails&id='
                + ','.join(ids[i:i + 50]), at)
        videos += r['items']

    seen = set()
    if OUT.exists():
        with open(OUT, newline='') as f:
            for row in csv.DictReader(f):
                seen.add((row['video_id'], row['bucket_hours']))

    new_rows = []
    for v in videos:
        if v['status']['privacyStatus'] != 'public':
            continue  # private/scheduled: no publish time to age against yet
        pub = datetime.datetime.fromisoformat(v['snippet']['publishedAt'].replace('Z', '+00:00'))
        age_h = (now - pub).total_seconds() / 3600
        for bucket, lo, hi in BUCKETS:
            if not (lo <= age_h <= hi):
                continue
            if (v['id'], str(bucket)) in seen:
                continue
            st = v.get('statistics', {})
            new_rows.append({
                'captured_at_utc': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                'video_id': v['id'],
                'bucket_hours': bucket,
                'age_hours': f'{age_h:.1f}',
                'published_at_utc': pub.strftime('%Y-%m-%dT%H:%M:%SZ'),
                'views': st.get('viewCount', 0),
                'likes': st.get('likeCount', 0),
                'comments': st.get('commentCount', 0),
                'duration_s': iso_seconds(v['contentDetails']['duration']),
                'privacy': v['status']['privacyStatus'],
                'title': v['snippet']['title'],
            })

    if not new_rows:
        print('no snapshots due')
        return
    for r in new_rows:
        print(f"{r['bucket_hours']}h | {r['video_id']} | age={r['age_hours']} | views={r['views']} likes={r['likes']} | {r['title'][:50]}")
    if dry:
        print(f'dry run: {len(new_rows)} row(s) not written')
        return
    write_header = not OUT.exists()
    with open(OUT, 'a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            w.writeheader()
        w.writerows(new_rows)
    print(f'appended {len(new_rows)} row(s) to {OUT}')


if __name__ == '__main__':
    main()
