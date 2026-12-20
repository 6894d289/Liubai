const paths={
grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
scan:'M3 8V5a2 2 0 0 1 2-2h3 M16 3h3a2 2 0 0 1 2 2v3 M21 16v3a2 2 0 0 1-2 2h-3 M8 21H5a2 2 0 0 1-2-2v-3 M3 12h18 M8 8h8 M8 16h8',
layers:'M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5',
history:'M3 4v5h5 M3.8 9a9 9 0 1 1-.1 6 M12 7v5l3 2',
gear:'M9 4l1-2h4l1 2 2 1 2-.2 2 3.5-1 2v3.4l1 2-2 3.5-2-.2-2 1-1 2h-4l-1-2-2-1-2 .2-2-3.5 1-2v-3.4l-1-2 2-3.5L7 5z M15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0',
book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',edit:'m15 5 4 4 M4 16l13-13q1-1 2 0l2 2q1 1 0 2L8 20l-5 1z',
clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2',pause:'M8 5v14M16 5v14',play:'M6 4v16l13-8z',down:'M6 9l6 6 6-6',right:'M9 6l6 6-6 6',
cam:'M9 5l1-2h4l1 2 1 1h4a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4z M16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0',eye:'M2 12Q12-3 22 12 12 27 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
phone:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2 M11 18h2',
hand:'M7 12V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-6a1.5 1.5 0 1 1 3 0v7-4a1.5 1.5 0 1 1 3 0v7q0 7-6.5 7-3.5 0-5.5-3l-4-6q-.5-3 2-2l2 2z',
expand:'M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6',
robot:'M12 7V3H9 M6 7h12q2 0 2 2v9q0 2-2 2H6q-2 0-2-2V9q0-2 2-2 M1 12v4 M23 12v4 M9 12v3 M15 12v3',
wave:'M2 13h5l3-8 4 14 3-6h5',leaf:'M4 17C-1 5 13 7 20 3c2 12-2 18-13 16 M3 22l12-12',send:'m3 10 18-7-7 18-3-8z M11 13 21 3',chat:'M21 11.5A9 8.5 0 0 1 9 20l-6 1 1-5A9 8.5 0 1 1 21 11.5 M8 10h8 M8 14h5',close:'M5 5l14 14M5 19 19 5',
shield:'M12 2 3 6v5q0 7 9 11 9-4 9-11V6z M8 12l3 3 5-6',
refresh:'M3 4v6h6 M3 10A9 9 0 1 1 4 17',check:'m5 12 4 4L20 5',swap:'M3 7h17l-4-4 M21 17H4l4 4',timer:'M20 14a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M10 2h4 M12 10v4l3 1 M19 7l2-2',
monitor:'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2 M12 18v3 M8 21h8',dots:'M4 12h.1M12 12h.1M20 12h.1',bookmark:'M6 3h12v18l-6-4-6 4z',coffee:'M4 8h13v7q0 5-5 5H9q-5 0-5-5z M17 9h2q6 4-2 6 M7 3v2m5-2v2',plus:'M5 12h14 M12 5v14',bell:'M5 11a7 7 0 0 1 14 0v4l2 3H3l2-3z M10 21h4'
};
export function i(n,s=18){return '<svg aria-hidden="true" width="'+s+'" height="'+s+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="'+(n=='pause'?3:1.8)+'" stroke-linejoin="round" stroke-linecap="round"><path d="'+paths[n]+'"/></svg>'}
