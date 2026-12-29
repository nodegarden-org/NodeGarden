/**
 * Fixture stand-in for a stored camera snapshot. It is a drawn
 * illustration, visibly labelled, so it can never pass for a real capture
 * (DS-C08: no fake images in real mode). Not a token consumer: artwork.
 */
const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
<rect width="400" height="300" fill="#DDE5E2"/>
<rect y="200" width="400" height="100" fill="#B9A58C"/>
<rect x="150" y="60" width="60" height="150" rx="14" fill="#F4F5F0" stroke="#9FAFA4"/>
<g fill="#5E9156"><ellipse cx="168" cy="92" rx="16" ry="9"/><ellipse cx="194" cy="126" rx="16" ry="9"/><ellipse cx="168" cy="160" rx="16" ry="9"/></g>
<g fill="#C44B43"><circle cx="176" cy="100" r="5"/><circle cx="186" cy="134" r="5"/></g>
<rect x="250" y="150" width="120" height="44" rx="6" fill="#F4F5F0" stroke="#9FAFA4"/>
<rect x="12" y="12" width="232" height="30" rx="6" fill="#182431"/>
<text x="24" y="32" font-family="sans-serif" font-size="14" fill="#FFFFFF">FIXTURE IMAGE · not a capture</text>
</svg>`;

export const FIXTURE_CAMERA_IMAGE = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
