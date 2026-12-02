"""Builds the Trees in Space logos in static/logos/: the same night sky, little world and ringed
planet with a different tree each (palm, pine, oak, cherry, baobab, maple). The site shows one at
random on every page load (app.py, logo_url). The app icon and favicon stay the palm (static/logo.svg
and the PNGs). Run: python make_logos.py"""
import os, re, sys

FRAME_HEAD = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#16264a"/><stop offset="1" stop-color="#0a1120"/></linearGradient>
    <radialGradient id="world" cx="0.5" cy="0.15" r="0.75"><stop offset="0" stop-color="#2c7a4f"/><stop offset="1" stop-color="#123524"/></radialGradient>
    <clipPath id="tile"><rect width="512" height="512" rx="{rx}"/></clipPath>
  </defs>
  <g clip-path="url(#tile)">
    <rect width="512" height="512" fill="url(#sky)"/>
    <g transform="{inner}">
    <g fill="#e6ecf5">
      <circle cx="70" cy="92" r="4"/><circle cx="148" cy="54" r="2.5"/><circle cx="430" cy="300" r="3"/>
      <circle cx="96" cy="230" r="2.5"/><circle cx="210" cy="96" r="2"/><circle cx="456" cy="200" r="2.5"/>
      <circle cx="58" cy="330" r="2"/><circle cx="300" cy="40" r="2"/>
    </g>
    <g transform="rotate(-20 412 116)">
      <path d="M340 116a72 16 0 0 1 144 0" fill="none" stroke="#f6d38a" stroke-width="8" stroke-linecap="round"/>
      <circle cx="412" cy="116" r="36" fill="#f0b94a"/>
      <path d="M412 80a36 36 0 0 1 0 72a50 50 0 0 0 0-72z" fill="#d99b2c"/>
      <path d="M340 116a72 16 0 0 0 144 0" fill="none" stroke="#f6d38a" stroke-width="8" stroke-linecap="round"/>
    </g>
    <ellipse cx="256" cy="560" rx="330" ry="170" fill="url(#world)"/>
    <ellipse cx="256" cy="560" rx="330" ry="170" fill="none" stroke="#5fd08a" stroke-width="7"/>
'''
FRAME_TAIL = '''    </g>
  </g>
</svg>
'''

TREES = {
"palm": '''<g transform="translate(270 300) scale(1.14) translate(-270 -300)">
    <path d="M232 404 C 236 330, 250 262, 286 196 L 300 202 C 268 266, 256 332, 258 404 Z" fill="#b5875a"/>
    <g stroke="#8a6440" stroke-width="5" stroke-linecap="round"><path d="M240 372 h18"/><path d="M243 334 h19"/><path d="M249 298 h20"/><path d="M259 262 h20"/><path d="M272 228 h19"/></g>
    <g fill="#5fd08a">
      <path d="M292 196 C 250 150, 186 150, 140 196 C 196 178, 246 184, 292 196 Z"/>
      <path d="M292 196 C 268 132, 214 104, 166 116 C 222 132, 262 158, 292 196 Z"/>
      <path d="M292 196 C 300 130, 340 96, 392 98 C 346 120, 314 152, 292 196 Z" fill="#4bb874"/>
      <path d="M292 196 C 346 166, 404 176, 436 220 C 386 196, 340 194, 292 196 Z"/>
      <path d="M292 196 C 330 210, 362 248, 364 290 C 340 252, 316 228, 292 196 Z" fill="#4bb874"/>
      <path d="M292 196 C 250 206, 210 238, 196 280 C 228 246, 258 224, 292 196 Z" fill="#4bb874"/>
    </g>
    <circle cx="282" cy="204" r="10" fill="#8a6440"/><circle cx="300" cy="210" r="9" fill="#8a6440"/>
    </g>''',
"pine": '''<rect x="241" y="340" width="30" height="72" rx="4" fill="#8a6440"/>
    <path d="M256 92 L 330 196 L 296 196 L 352 270 L 308 270 L 372 352 L 140 352 L 204 270 L 160 270 L 216 196 L 182 196 Z" fill="#2f9e63"/>
    <path d="M256 92 L 330 196 L 296 196 L 352 270 L 308 270 L 372 352 L 256 352 Z" fill="#5fd08a"/>
    <g fill="#e6ecf5" opacity=".9"><path d="M256 92 L 280 126 L 262 120 L 250 130 L 238 122 Z"/></g>''',
"oak": '''<path d="M238 410 C 242 360, 240 320, 226 286 L 246 282 C 252 300, 256 312, 258 322 C 266 300, 280 284, 300 272 L 310 288 C 286 306, 274 330, 276 410 Z" fill="#8a6440"/>
    <g fill="#2f9e63"><circle cx="186" cy="236" r="62"/><circle cx="330" cy="232" r="66"/><circle cx="258" cy="268" r="58"/></g>
    <g fill="#4bb874"><circle cx="216" cy="176" r="70"/><circle cx="300" cy="170" r="68"/><circle cx="160" cy="218" r="40"/><circle cx="360" cy="214" r="42"/></g>
    <g fill="#5fd08a"><circle cx="252" cy="132" r="60"/><circle cx="206" cy="160" r="34"/><circle cx="302" cy="150" r="36"/></g>
    <g fill="#f0b94a"><circle cx="200" cy="230" r="6"/><circle cx="310" cy="250" r="6"/><circle cx="262" cy="190" r="6"/></g>''',
"cherry": '''<path d="M244 410 C 248 352, 244 310, 222 270 C 200 236, 168 222, 140 222 L 142 208 C 176 208, 208 222, 230 250 C 236 220, 236 196, 226 170 L 242 166 C 252 196, 254 226, 248 258 C 270 226, 304 206, 350 202 L 352 218 C 306 224, 274 250, 262 290 C 260 330, 262 370, 268 410 Z" fill="#5a3b2c"/>
    <g fill="#e982b0"><circle cx="150" cy="200" r="42"/><circle cx="352" cy="196" r="46"/><circle cx="236" cy="150" r="52"/><circle cx="300" cy="170" r="44"/><circle cx="192" cy="168" r="40"/></g>
    <g fill="#f4a6c8"><circle cx="176" cy="188" r="34"/><circle cx="330" cy="180" r="34"/><circle cx="250" cy="126" r="38"/><circle cx="214" cy="146" r="26"/><circle cx="292" cy="148" r="28"/><circle cx="140" cy="220" r="18"/><circle cx="372" cy="214" r="20"/></g>
    <g fill="#fde2ee"><circle cx="246" cy="110" r="10"/><circle cx="320" cy="168" r="8"/><circle cx="172" cy="178" r="8"/></g>
    <g fill="#f4a6c8"><ellipse cx="120" cy="300" rx="7" ry="4" transform="rotate(30 120 300)"/><ellipse cx="380" cy="310" rx="7" ry="4" transform="rotate(-20 380 310)"/><ellipse cx="330" cy="360" rx="6" ry="3.5"/></g>''',
"baobab": '''<path d="M212 410 C 200 350, 204 300, 226 252 L 222 214 L 238 212 L 246 246 L 252 194 L 262 194 L 268 246 L 278 210 L 294 214 L 288 252 C 310 300, 314 350, 302 410 Z" fill="#a3764f"/>
    <path d="M264 410 C 276 350, 276 300, 262 256 L 286 252 C 306 300, 312 350, 302 410 Z" fill="#8a6440"/>
    <path d="M230 222 C 206 200, 178 194, 152 196 M 286 220 C 316 198, 346 192, 372 196 M 257 200 L 257 168" stroke="#a3764f" stroke-width="12" stroke-linecap="round" fill="none"/>
    <g fill="#4bb874"><ellipse cx="150" cy="186" rx="52" ry="24"/><ellipse cx="374" cy="186" rx="54" ry="24"/><ellipse cx="257" cy="160" rx="62" ry="28"/></g>
    <g fill="#5fd08a"><ellipse cx="146" cy="176" rx="36" ry="15"/><ellipse cx="376" cy="176" rx="38" ry="15"/><ellipse cx="257" cy="148" rx="44" ry="17"/></g>''',
"maple": '''<path d="M240 410 C 244 360, 244 320, 236 290 L 254 288 C 256 300, 258 310, 258 318 C 266 304, 278 294, 292 288 L 300 302 C 280 312, 272 332, 274 410 Z" fill="#6b4a33"/>
    <g fill="#c4572a"><circle cx="196" cy="232" r="58"/><circle cx="318" cy="230" r="60"/><circle cx="256" cy="262" r="50"/></g>
    <g fill="#e8833a"><circle cx="220" cy="172" r="64"/><circle cx="298" cy="174" r="62"/><circle cx="170" cy="220" r="36"/><circle cx="348" cy="214" r="38"/></g>
    <g fill="#f0b94a"><circle cx="256" cy="132" r="54"/><circle cx="214" cy="160" r="30"/><circle cx="304" cy="152" r="32"/></g>
    <g fill="#e8833a"><path d="M150 350 l8 -10 l4 8 l10 -2 l-6 10 z"/><path d="M372 340 l8 -10 l4 8 l10 -2 l-6 10 z"/><path d="M320 380 l7 -9 l3 7 l9 -2 l-5 9 z" fill="#f0b94a"/></g>''',
}

def build(tree, rx=112, inner=""):
    return FRAME_HEAD.format(rx=rx, inner=inner) + "    " + TREES[tree] + "\n" + FRAME_TAIL

if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "static", "logos")
    os.makedirs(out, exist_ok=True)
    for t in TREES:
        open(os.path.join(out, f"{t}.svg"), "w").write(build(t))
