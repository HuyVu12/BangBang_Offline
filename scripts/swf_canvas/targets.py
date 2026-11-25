"""Enumerate the SWFs the HTML5 client plays through Ruffle today."""
import json
import os

CRYSTAL_DIR = 'html5/assets/m81330/crystals/movies'


def menu_movies(www: str) -> dict:
    """url -> nativeMovie descriptor, from every html5 catalog."""
    found = {}

    def walk(o):
        if isinstance(o, dict):
            nm = o.get('nativeMovie')
            if isinstance(nm, dict) and nm.get('url'):
                found.setdefault(nm['url'], nm)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    h5 = os.path.join(www, 'html5')
    for name in sorted(os.listdir(h5)):
        if name.endswith('.json'):
            with open(os.path.join(h5, name), encoding='utf-8') as f:
                walk(json.load(f))
    return found


def crystal_movies(www: str) -> list:
    d = os.path.join(www, CRYSTAL_DIR)
    return sorted('/' + CRYSTAL_DIR + '/' + n for n in os.listdir(d) if n.endswith('.swf'))
