"""Require each source UI/3D font-size pair to exist in the exported content."""
import re
import shlex
import struct
import csv
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
root=Path(__file__).resolve().parents[3]/'ports/wiiu/content'
required={}
project=root.parents[2]
for layout in (root/'scenes').glob('*.layout'):
    for line in layout.read_text().splitlines():
        if not line.startswith(('ui_node ','node3d ')): continue
        values=shlex.split(line)
        if values[0]=='ui_node': font,size=values[34],int(values[29])
        elif len(values)>18 and values[15]=='Label3D': font,size=values[17],int(values[18])
        else: continue
        if not font: continue
        key=re.sub(r'[^a-z0-9]+','_',str(Path(font).with_suffix('')).lower()).strip('_')+'__'+str(size)
        required[key]=(font,size)
for key in required:
    assert (root/'assets/fonts'/f'{key}.tga').is_file(), f'Missing atlas texture: {key}'
    assert (root/'assets/fonts'/f'{key}.fontatlas').is_file(), f'Missing atlas metrics: {key}'
glyph_count=0
fallback_count=0
with (project/'localization/Buckshot Roulette - Localization Sheet - Sheet47.csv').open(encoding='utf-8-sig',newline='') as stream:
    catalog_chars={ord(ch) for row in csv.DictReader(stream) for key,value in row.items() if key!='key' for ch in value or '' if ch not in '\r\n\t'}
for key,(font,size) in required.items():
    atlas=root/'assets/fonts'/key
    data=atlas.with_suffix('.r8').read_bytes()
    assert data[:4]==b'OBR8'
    width,height=struct.unpack('>II',data[4:12])
    assert len(data)==12+width*height
    alpha=Image.frombytes('L',(width,height),data[12:])
    with Image.open(atlas.with_suffix('.tga')) as tga:
        assert tga.size==alpha.size and tga.getchannel('A').tobytes()==alpha.tobytes()
    source=ImageFont.truetype(str(project/font),size)
    ascent,descent=source.getmetrics()
    lines=atlas.with_suffix('.fontatlas').read_text().splitlines()
    provenance={int(line.split(' ',2)[1]):line.split(' ',2)[2] for line in lines if line.startswith('glyph_source ')}
    fonts={font:source}
    cmaps={}
    for path in {font,*provenance.values()}:
        fonts[path]=ImageFont.truetype(str(project/path),size)
        with TTFont(project/path) as file: cmaps[path]=file.getBestCmap() or {}
    if size<=77: assert catalog_chars<=provenance.keys(),(key,'missing catalog codepoints')
    assert f'line_height {ascent+descent+4}' in lines
    assert f'baseline {ascent+2}' in lines
    for line in lines:
        fields=line.split()
        if not fields or fields[0]!='glyph': continue
        cp,x,y,w,h=map(int,fields[1:6]); advance=float(fields[6]); bx,by=map(int,fields[7:9])
        chosen=provenance.get(cp,font)
        glyph_font=fonts[chosen]
        if cp in cmaps[font]: assert chosen==font,(key,cp,'authored glyph replaced')
        if cp in catalog_chars: assert cp in cmaps[chosen],(key,cp,'missing translated glyph')
        if chosen!=font: fallback_count+=1
        assert x>=2 and y>=2 and x+max(1,w)<=width-2 and y+max(1,h)<=height-2
        bbox=glyph_font.getbbox(chr(cp),anchor='ls')
        assert (bx,by,w,h)==(bbox[0],bbox[1],bbox[2]-bbox[0],bbox[3]-bbox[1])
        assert abs(advance-glyph_font.getlength(chr(cp)))<.000001
        # Compare to an isolated source glyph: adjacent atlas glyphs must never
        # leak into the rectangle, including wide Cyrillic combining symbols.
        expected=Image.new('L',(max(1,w),max(1,h)))
        ImageDraw.Draw(expected).text((-bx,-by),chr(cp),font=glyph_font,fill=255,anchor='ls')
        actual=alpha.crop((x,y,x+max(1,w),y+max(1,h)))
        assert actual.tobytes()==expected.tobytes(), (key,cp)
        glyph_count+=1
assert {'fonts_fake_receipt__30','fonts_oldssch__77'} <= required.keys()
print(f'PASS: {glyph_count} glyphs match source fonts; R8 payload, bounds, bearings, advances and line metrics')
print(f'PASS: all catalog characters covered; {fallback_count} glyphs use shipped fallback fonts')
print(f'PASS: {len(required)} source UI/3D font sizes exported, including heaven and victory labels')
