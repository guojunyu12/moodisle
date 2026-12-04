"""Import the visible page captures and attach their source positions to existing licensed originals."""
import json
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

project = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project))
from reference_demo import DEFAULT_PATH, ingest, ingest_manifest

def import_captures(manifests):
    public = project / 'public'
    base = {row['id']:row for row in json.loads((public/'catalog.json').read_text())}
    def read(name):
        return json.loads((manifests/name).read_text())
    print(ingest_manifest(DEFAULT_PATH, manifests/'demo-seed.json', public))
    matched = []
    for match in read('demo-existing-matches.json'):
        source = base[match['local_id']]
        matched.append({**source, **match, 'reference_media_url':match.get('reference_media_url') or source.get('reference_media_url') or source.get('original_asset_url'),
                        'demo_collections':list(match.get('reference_positions',{}))})
    print(ingest(DEFAULT_PATH, matched))
    if (manifests/'demo-topic-covers.json').is_file():
        cards = read('demo-topic-covers.json')
        if any(not (public/card['src'].lstrip('/')).is_file() for card in cards):
            raise ValueError('A topic cover file is missing')
        if (manifests/'demo-topic-text-links.json').is_file():
            cards.extend(read('demo-topic-text-links.json'))
        out = public / 'assets/demo-reference/topics.json'
        temp = out.with_suffix('.tmp')
        temp.write_text(json.dumps(cards, ensure_ascii=False,separators=(',',':')))
        temp.replace(out)

if __name__=='__main__':
    import_captures(Path(sys.argv[1]))
