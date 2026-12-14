// What the control room is built from: text put on the page as text, the icons, the buddy, the theme and the one dialog.
(function () {
  "use strict";
  // a script error is written on the page itself, so a test that only reads the page can see it
  window.addEventListener("error", function (e) {
    var el = document.documentElement;
    el.dataset.error = (el.dataset.error ? el.dataset.error + " | " : "") + (e.message || "error") + " @" + (e.filename || "").split("/").pop() + ":" + e.lineno;
  });
  window.addEventListener("unhandledrejection", function (e) {
    var el = document.documentElement;
    el.dataset.error = (el.dataset.error ? el.dataset.error + " | " : "") + "promise: " + String(e.reason && e.reason.message || e.reason);
  });

  var SVG = "http://www.w3.org/2000/svg";
  var ICON = {
    find: '<circle cx="10.5" cy="10.5" r="6.75"/><path d="m16 16 5 5"/>',
    display: '<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8m-4-3v3"/>',
    panels: '<rect x="2.5" y="4" width="19" height="16" rx="2.5"/><path d="M9 4v16"/>',
    layers: '<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',
    pulse: '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
    lintel: '<g stroke="none"><path fill="currentColor" d="M2 5 12 1l10 4-10 4z"/><path fill="currentColor" d="M2 7.5 10.8 11v11L2 18.5z"/><path fill="currentColor" opacity=".62" d="M13.2 11 22 7.5v5.2l-8.8 3.6z"/><path fill="currentColor" opacity=".94" d="M13.2 18.5 22 15v3.5L13.2 22z"/></g>',
    disclose: '<path d="m9 5 7 7-7 7" stroke-width="2.5"/>',
    home: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    flag: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
    bot: '<rect x="4" y="8" width="16" height="11" rx="4"/><path d="M12 8V4"/><circle cx="12" cy="3" r="1"/><path d="M9 13h.01M15 13h.01"/>',
    bell: '<path d="M6 9a6 6 0 0 1 12 0c0 6 2 7 2 7H4s2-1 2-7Z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    ok: '<path d="m5 12 5 5 9-10"/>', no: '<path d="M6 6l12 12M18 6 6 18"/>', to: '<path d="m9 6 6 6-6 6"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    dot: '<circle cx="12" cy="12" r="8"/>', ring: '<circle cx="12" cy="12" r="8" stroke-dasharray="3 3"/>',
    half: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor"/>',
    task: '<rect x="5" y="4" width="14" height="17" rx="2.5"/><path d="M9 4.5V3h6v1.5M9 10h6M9 14h6M9 18h3"/>',
    build: '<path d="M4 20 14 10"/><path d="m12 5 7 7-2.5 2.5-7-7Z"/><path d="m14 3 7 7"/>',
    check: '<path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.8 3h10.400a2 2 0 0 0 1.8-3L14 9V3"/><path d="M8 15h8"/>',
    save: '<path d="M5 4h11l3 3v13H5Z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>',
    you: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.400 3.600-7 8-7s8 2.600 8 7"/>',
    shield: '<path d="M12 3 5 6v6c0 4.500 3 7.500 7 9 4-1.500 7-4.500 7-9V6Z"/>',
    moon: '<path d="M20 14.500A8.500 8.500 0 1 1 9.500 4a7 7 0 0 0 10.500 10.500Z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/>',
    back: '<path d="M9 7 4 12l5 5"/><path d="M4 12h11a5 5 0 0 1 0 10h-2"/>',
    box: '<path d="m12 3 8 4.500v9L12 21l-8-4.500v-9Z"/><path d="m4 7.500 8 4.500 8-4.500M12 12v9"/>',
    gear: '<circle cx="12" cy="12" r="3.200"/><path d="M12 2.500v3M12 18.500v3M2.500 12h3M18.500 12h3M5.300 5.300l2.100 2.100M16.600 16.600l2.100 2.100M5.300 18.700l2.100-2.100M16.600 7.400l2.100-2.100"/>',
    play: '<path d="M8 5v14l11-7Z" fill="currentColor"/>', pause: '<path d="M8 5v14M16 5v14"/>',
    prev: '<path d="M18 6 9 12l9 6Z" fill="currentColor"/><path d="M6 5v14"/>', next: '<path d="m6 6 9 6-9 6Z" fill="currentColor"/><path d="M18 5v14"/>',
    down: '<path d="m6 9 6 6 6-6"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    file: '<path d="M7 3h7l4 4v14H7Z"/><path d="M14 3v4h4M10 12h5M10 16h5"/>', edit: '<path d="m4 20 1-5L16 4l4 4L9 19Z"/><path d="m14 6 4 4"/>',
    term: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m7 9 3 3-3 3M13 15h4"/>', list: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6h.01M4 12h.01M4 18h.01"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.500 3 14 0 18M12 3c-3 3.500-3 14 0 18"/>',
    live: '<circle cx="12" cy="12" r="3" fill="currentColor"/><path d="M6.500 6.500a8 8 0 0 0 0 11M17.500 6.500a8 8 0 0 1 0 11"/>',
    alert: '<path d="M12 4 3 20h18Z"/><path d="M12 10v4M12 17h.01"/>', zzz: '<path d="M5 7h7l-7 9h7M15 5h5l-5 6h5"/>'
  };
  // the buddy: one drawing, shown differently by the classes on its wrapper
  var ART = {
    buddy: '<svg viewBox="0 0 120 120">' +
      '<ellipse class="shade" cx="60" cy="110" rx="30" ry="5"/>' +
      '<g class="all"><ellipse class="foot foot-l" cx="46" cy="103" rx="10" ry="6"/><ellipse class="foot foot-r" cx="74" cy="103" rx="10" ry="6"/>' +
      '<path class="torso" d="M60 22c24 0 38 16 38 42 0 24-14 40-38 40S22 88 22 64c0-26 14-42 38-42Z"/>' +
      '<path class="belly" d="M60 58c14 0 22 9 22 22 0 12-9 19-22 19s-22-7-22-19c0-13 8-22 22-22Z"/>' +
      '<ellipse class="arm arm-l" cx="24" cy="72" rx="7" ry="11"/><ellipse class="arm arm-r" cx="96" cy="72" rx="7" ry="11"/>' +
      '<circle class="blush" cx="38" cy="66" r="6"/><circle class="blush" cx="82" cy="66" r="6"/>' +
      '<g class="eyes"><ellipse class="white" cx="46" cy="54" rx="9" ry="10"/><ellipse class="white" cx="74" cy="54" rx="9" ry="10"/>' +
      '<g class="pupils"><circle cx="46" cy="55" r="4.500"/><circle cx="74" cy="55" r="4.500"/><circle class="glint" cx="47.500" cy="53" r="1.500"/><circle class="glint" cx="75.500" cy="53" r="1.500"/></g></g>' +
      '<g class="happy"><path d="M38 56q8-9 16 0"/><path d="M66 56q8-9 16 0"/></g>' +
      '<g class="shut"><path d="M38 55h16"/><path d="M66 55h16"/></g>' +
      '<g class="swirl"><path d="M40 54a6 6 0 1 1 6 6 3.500 3.500 0 1 1 0-7"/><path d="M68 54a6 6 0 1 1 6 6 3.500 3.500 0 1 1 0-7"/></g>' +
      '<path class="mouth smile" d="M53 70q7 7 14 0"/><ellipse class="mouth oh" cx="60" cy="72" rx="3.500" ry="4.500"/><path class="mouth frown" d="M53 75q7-6 14 0"/>' +
      '<g class="hat"><path d="M32 34c0-17 13-24 28-24s28 7 28 24Z"/><rect x="26" y="32" width="68" height="7" rx="3.500"/><rect x="56" y="8" width="8" height="24" rx="4" class="stripe"/></g>' +
      '<g class="specs"><circle cx="46" cy="54" r="12.500"/><circle cx="74" cy="54" r="12.500"/><path d="M58.500 54h3"/></g></g>' +
      '<g class="prop laptop"><rect x="38" y="84" width="44" height="26" rx="4"/><rect x="32" y="108" width="56" height="5" rx="2.500" class="base"/><circle cx="60" cy="97" r="3" class="led"/></g>' +
      '<g class="prop paper"><rect x="40" y="78" width="40" height="32" rx="4"/><path d="M47 87h26M47 94h26M47 101h16"/></g>' +
      '<g class="prop pencil"><path d="M92 92 104 58l8 3-12 34-9 6Z"/><path d="m104 58 2-6 8 3-2 6Z" class="rubber"/></g>' +
      '<g class="prop glass"><circle cx="98" cy="84" r="11"/><path d="m106 92 9 10"/></g>' +
      '<g class="prop dots"><circle cx="96" cy="26" r="4"/><circle cx="106" cy="16" r="5"/><circle cx="88" cy="34" r="3"/></g>' +
      '<g class="prop zzz"><path d="M92 30h10l-10 10h10"/><path d="M106 12h7l-7 7h7"/></g>' +
      '<g class="prop sparks"><path d="M16 26v10M11 31h10"/><path d="M104 20v12M98 26h12"/><path d="M100 96v8M96 100h8"/></g>' +
      '<g class="prop stars"><path d="m30 14 2 5 5 .500-4 3.500 1 5-4-3-4 3 1-5-4-3.500 5-.500Z"/><path d="m92 10 2 5 5 .500-4 3.500 1 5-4-3-4 3 1-5-4-3.500 5-.500Z"/></g>' +
      '<path class="prop sweat" d="M92 40c4 6 6 9 6 12a6 6 0 0 1-12 0c0-3 2-6 6-12Z"/></svg>',
    // the furniture of the workshop: one piece per kind of tool, 140 by 150 with its feet on the floor
    shelf: '<svg viewBox="0 0 140 150"><rect class="w" x="12" y="6" width="116" height="144" rx="9"/><rect class="c" x="20" y="14" width="100" height="38" rx="4"/><rect class="c" x="20" y="58" width="100" height="38" rx="4"/>' +
      '<rect class="w2" x="20" y="102" width="100" height="40" rx="4"/><path class="k" d="M70 104v36"/><circle class="kn" cx="62" cy="122" r="2.500"/><circle class="kn" cx="78" cy="122" r="2.500"/>' +
      '<rect class="b1" x="24" y="22" width="9" height="30" rx="2"/><rect class="b2" x="35" y="26" width="8" height="26" rx="2"/><rect class="b3" x="45" y="20" width="10" height="32" rx="2"/><rect class="b4 pull" x="57" y="24" width="9" height="28" rx="2"/>' +
      '<rect class="b1" x="68" y="27" width="8" height="25" rx="2"/><rect class="b5" x="78" y="21" width="11" height="31" rx="2"/><rect class="b2" x="93" y="24" width="8" height="28" rx="2" transform="rotate(14 97 52)"/>' +
      '<rect class="b3" x="24" y="68" width="10" height="28" rx="2"/><rect class="b5" x="36" y="64" width="9" height="32" rx="2"/><rect class="b1 pull p2" x="47" y="70" width="8" height="26" rx="2"/><rect class="b4" x="57" y="66" width="11" height="30" rx="2"/>' +
      '<rect class="b2" x="84" y="88" width="30" height="8" rx="2"/><rect class="b3" x="88" y="80" width="24" height="8" rx="2"/></svg>',
    board: '<svg viewBox="0 0 140 150"><path class="leg" d="M34 150l8-42M106 150l-8-42"/><rect class="w" x="8" y="8" width="124" height="104" rx="9"/><rect class="pp" x="15" y="15" width="110" height="90" rx="5"/>' +
      '<g class="row"><rect class="cb" x="24" y="24" width="9" height="9" rx="2.500"/><path class="tk" d="M26 28.500l2.500 2.500 4-5"/><rect class="ln" x="39" y="26" width="62" height="5" rx="2.500"/></g>' +
      '<g class="row"><rect class="cb" x="24" y="40" width="9" height="9" rx="2.500"/><path class="tk" d="M26 44.500l2.500 2.500 4-5"/><rect class="ln" x="39" y="42" width="48" height="5" rx="2.500"/></g>' +
      '<g class="row"><rect class="cb" x="24" y="56" width="9" height="9" rx="2.500"/><path class="tk" d="M26 60.500l2.500 2.500 4-5"/><rect class="ln" x="39" y="58" width="70" height="5" rx="2.500"/></g>' +
      '<g class="row"><rect class="cb" x="24" y="72" width="9" height="9" rx="2.500"/><path class="tk" d="M26 76.500l2.500 2.500 4-5"/><rect class="ln" x="39" y="74" width="40" height="5" rx="2.500"/></g>' +
      '<g class="row"><rect class="cb" x="24" y="88" width="9" height="9" rx="2.500"/><path class="tk" d="M26 92.500l2.500 2.500 4-5"/><rect class="ln" x="39" y="90" width="56" height="5" rx="2.500"/></g>' +
      '<rect class="w2" x="40" y="110" width="60" height="6" rx="3"/><rect class="mk" x="50" y="105" width="18" height="6" rx="3"/></svg>',
    desk: '<svg viewBox="0 0 140 150"><rect class="d" x="14" y="106" width="8" height="44"/><rect class="d" x="118" y="106" width="8" height="44"/><rect class="w2" x="78" y="106" width="40" height="28" rx="3"/><circle class="kn" cx="98" cy="120" r="2.500"/>' +
      '<rect class="d" x="62" y="80" width="16" height="14"/><rect class="w2" x="50" y="91" width="40" height="6" rx="3"/><rect class="w" x="24" y="14" width="92" height="70" rx="9"/><rect class="c" x="31" y="21" width="78" height="56" rx="4"/>' +
      '<rect class="cl c1" x="38" y="29" width="30" height="4" rx="2"/><rect class="cl c2" x="45" y="38" width="46" height="4" rx="2"/><rect class="cl c3" x="45" y="47" width="26" height="4" rx="2"/><rect class="cl c4" x="38" y="56" width="40" height="4" rx="2"/><rect class="cl c5" x="45" y="65" width="52" height="4" rx="2"/>' +
      '<rect class="w" x="6" y="96" width="128" height="11" rx="4"/><rect class="mug" x="14" y="82" width="14" height="14" rx="3"/><path class="k" d="M28 86h4v6h-4"/><path class="steam" d="M18 78q-3-4 0-8M24 78q3-4 0-8"/></svg>',
    terminal: '<svg viewBox="0 0 140 150"><rect class="d" x="32" y="118" width="7" height="32"/><rect class="d" x="101" y="118" width="7" height="32"/><rect class="w2" x="28" y="134" width="84" height="6" rx="3"/><rect class="d" x="22" y="110" width="96" height="9" rx="3"/>' +
      '<rect class="w" x="12" y="10" width="116" height="102" rx="15"/><rect class="c" x="22" y="20" width="96" height="68" rx="9"/><rect class="w2" x="24" y="96" width="44" height="6" rx="3"/><circle class="led" cx="104" cy="99" r="3.500"/><circle class="kn" cx="92" cy="99" r="3"/></svg>',
    bench: '<svg viewBox="0 0 140 150"><rect class="d" x="16" y="110" width="8" height="40"/><rect class="d" x="116" y="110" width="8" height="40"/><rect class="w2" x="30" y="110" width="80" height="24" rx="3"/><circle class="kn" cx="70" cy="122" r="2.500"/>' +
      '<path class="gl" d="M30 44h16v20l14 30a4 4 0 0 1-4 6H20a4 4 0 0 1-4-6l14-30z"/><path class="lq" d="M23 80h30l7 14a4 4 0 0 1-4 6H20a4 4 0 0 1-4-6z"/><rect class="gl" x="27" y="40" width="22" height="5" rx="2.500"/>' +
      '<circle class="bub u1" cx="34" cy="90" r="3"/><circle class="bub u2" cx="42" cy="86" r="2.200"/><circle class="bub u3" cx="38" cy="94" r="1.800"/>' +
      '<rect class="gl" x="70" y="38" width="10" height="58" rx="5"/><rect class="lq" x="70" y="66" width="10" height="30" rx="5"/><rect class="gl" x="86" y="38" width="10" height="58" rx="5"/><rect class="lq" x="86" y="58" width="10" height="38" rx="5"/><rect class="gl" x="102" y="38" width="10" height="58" rx="5"/><rect class="lq" x="102" y="72" width="10" height="24" rx="5"/>' +
      '<circle class="bub u2" cx="75" cy="74" r="1.800"/><circle class="bub u1" cx="91" cy="68" r="1.800"/><circle class="bub u3" cx="107" cy="80" r="1.800"/>' +
      '<rect class="d" x="64" y="56" width="54" height="5" rx="2.500"/><rect class="w" x="6" y="100" width="128" height="11" rx="4"/><circle class="lamp2" cx="124" cy="92" r="5"/></svg>',
    window: '<svg viewBox="0 0 140 150"><circle class="w" cx="70" cy="66" r="58"/><circle class="sky" cx="70" cy="66" r="49"/><circle class="st" cx="40" cy="44" r="1.500"/><circle class="st" cx="100" cy="36" r="1.800"/><circle class="st" cx="108" cy="84" r="1.300"/><circle class="st" cx="34" cy="86" r="1.600"/><circle class="st" cx="62" cy="26" r="1.200"/>' +
      '<circle class="pl" cx="70" cy="68" r="24"/><path class="ld" d="M54 60c5-7 13-6 15-1s-3 8-8 8-9-2-7-7ZM72 76c4-3 11-2 13 2s-2 9-7 9-9-7-6-11Z"/><ellipse class="orb" cx="70" cy="68" rx="40" ry="11"/><g class="spin"><circle class="sat" cx="110" cy="68" r="4.500"/></g>' +
      '<path class="k2" d="M70 8v116M12 66h116"/><rect class="w2" x="18" y="124" width="104" height="9" rx="4.500"/></svg>',
    // the machines on the belt: one per step of a milestone, 96 by 72 with its base on the belt
    "m-task": '<svg viewBox="0 0 96 72"><rect class="pp" x="27" y="16" width="44" height="42" rx="4" transform="rotate(-7 48 36)"/><rect class="pp" x="26" y="10" width="44" height="44" rx="4"/><path class="k" d="M34 21h28M34 29h28M34 37h18"/><path class="w" d="M12 44h72l-6 28H18z"/><path class="w2" d="M12 44h72l-2 9H14z"/></svg>',
    "m-build": '<svg viewBox="0 0 96 72"><rect class="d" x="16" y="58" width="8" height="14"/><rect class="d" x="72" y="58" width="8" height="14"/><rect class="w" x="8" y="48" width="80" height="11" rx="4"/><path class="w2" d="M26 28h44v7c-9 0-13 4-13 8v5H39v-5c0-4-4-8-13-8z"/>' +
      '<g class="ham"><rect class="hh" x="62" y="14" width="5" height="26" rx="2.500"/><rect class="hd" x="52" y="4" width="25" height="13" rx="3.500"/></g><path class="spk" d="M40 24l-5-7M48 22v-8M56 24l5-7"/></svg>',
    "m-check": '<svg viewBox="0 0 96 72"><path class="w" d="M10 72V26a15 15 0 0 1 15-15h46a15 15 0 0 1 15 15v46H73V31a5 5 0 0 0-5-5H28a5 5 0 0 0-5 5v41z"/><rect class="beam" x="24" y="27" width="48" height="5" rx="2.500"/><circle class="lamp2" cx="48" cy="18.500" r="4.500"/></svg>',
    "m-review": '<svg viewBox="0 0 96 72"><rect class="d" x="18" y="60" width="8" height="12"/><rect class="d" x="70" y="60" width="8" height="12"/><rect class="w" x="8" y="52" width="80" height="9" rx="4"/><rect class="pp" x="28" y="46" width="40" height="7" rx="2"/>' +
      '<path class="w2" d="M22 52V12h52v40h-9V21H31v31z"/><g class="stp"><rect class="hh" x="45" y="12" width="6" height="14"/><rect class="hd" x="35" y="24" width="26" height="11" rx="3.500"/></g><circle class="lamp2" cx="67" cy="16.500" r="3"/></svg>',
    trolley: '<svg viewBox="0 0 64 84"><rect class="w2" x="6" y="4" width="22" height="6" rx="3"/><rect class="w2" x="14" y="6" width="7" height="64" rx="3"/><rect class="w" x="14" y="67" width="46" height="6" rx="2"/><rect class="crt" x="24" y="37" width="33" height="30" rx="4"/><rect class="crb" x="24.500" y="45" width="32" height="13"/><rect class="crt" x="27" y="15" width="27" height="22" rx="4"/><rect class="crb" x="27.500" y="21" width="26" height="10"/><circle class="d" cx="18" cy="74" r="9"/><circle class="w2" cx="18" cy="74" r="3.500"/></svg>',
    "m-save": '<svg viewBox="0 0 96 72"><rect class="w" x="12" y="6" width="72" height="66" rx="11"/><rect class="w2" x="20" y="14" width="56" height="50" rx="7"/><g class="dial"><circle class="d" cx="48" cy="39" r="14"/><path class="k" d="M48 29v20M38 39h20"/></g><circle class="lamp2" cx="69" cy="21" r="3.500"/></svg>'
  };
  var NAMES = ["Mochi", "Pip", "Juno", "Bolt", "Nori", "Tofu", "Pixel", "Biscuit", "Olive", "Miso", "Dot", "Fig", "Waffle", "Kiwi", "Pebble", "Sunny"];
  var MAKERS = ["claude", "openai", "gemini", "mistral"];

  function icon(name) {
    var s = document.createElementNS(SVG, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "1.75"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
    s.setAttribute("aria-hidden", "true"); s.innerHTML = ICON[name] || "";
    return s;
  }
  // h("div.card", {id: "x"}, child, "text"): every piece of run data goes in as a text node, never as markup
  function h(spec, attrs) {
    var parts = spec.split("."), el = document.createElement(parts[0] || "div");
    if (parts.length > 1) el.className = parts.slice(1).join(" ");
    var from = 1;
    if (attrs && typeof attrs === "object" && !attrs.nodeType && !Array.isArray(attrs)) {
      from = 2;
      Object.keys(attrs).forEach(function (k) {
        if (attrs[k] === null || attrs[k] === undefined || attrs[k] === false) return;
        if (k === "on") Object.keys(attrs.on).forEach(function (e) { el.addEventListener(e, attrs.on[e]); });
        else el.setAttribute(k, attrs[k] === true ? "" : attrs[k]);
      });
    }
    for (var i = from; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c === null || c === undefined || c === false) return el;
    if (Array.isArray(c)) c.forEach(function (x) { add(el, x); });
    else el.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
    return el;
  }
  function fill(el) { el.textContent = ""; for (var i = 1; i < arguments.length; i++) add(el, arguments[i]); return el; }
  function readableName(value) {
    var text = String(value || "").replace(/[-_]+/g, " ").trim();
    return text ? text[0].toUpperCase() + text.slice(1) : "Untitled project";
  }
  function projectName(project) {
    var folder = String(project.workspace || "").split("/").filter(Boolean).pop();
    var name = project.name || "";
    return readableName(folder && (name === folder || name.startsWith(folder + "-")) ? folder : name);
  }
  function money(n) { return n === null || n === undefined ? "n/a" : "$" + Number(n).toFixed(n < 10 ? 2 : n < 100 ? 1 : 0); }
  function span(s) {
    s = Math.round(Number(s) || 0);
    if (s < 60) return s + " s";
    if (s < 3600) return Math.floor(s / 60) + " min" + (s < 600 && s % 60 ? " " + (s % 60) + " s" : "");
    return Math.floor(s / 3600) + " h " + Math.floor((s % 3600) / 60) + " min";
  }
  function ago(ts) {
    var s = Date.now() / 1000 - ts;
    if (!ts) return "never";
    if (s < 90) return "just now";
    if (s < 3600) return Math.round(s / 60) + " minutes ago";
    if (s < 172800) return Math.round(s / 3600) + " hours ago";
    return Math.round(s / 86400) + " days ago";
  }
  function clock(ts) { if (!ts) return "later"; var d = new Date(ts * 1000); return ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2); }
  function count(n, one, many) { return n + " " + (n === 1 ? one : many || one + "s"); }
  function thousands(n) { n = Number(n) || 0; return n >= 1000 ? Math.round(n / 1000) + "k" : String(n); }
  function hash(text) { var n = 0; for (var i = 0; i < text.length; i++) n = (n * 31 + text.charCodeAt(i)) >>> 0; return n; }
  function nameOf(key) { return NAMES[hash(key) % NAMES.length]; }
  function tone(maker) { var m = (maker || "").toLowerCase(); return MAKERS.indexOf(m) >= 0 ? m : "other"; }
  function get(url) { return fetch(url, {cache: "no-store"}).then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }); }
  function still() { return matchMedia("(prefers-reduced-motion: reduce)").matches; }
  // swap one of a family of classes ("mood-think" for "mood-type") without touching the others
  function set(el, family, value) {
    var keep = el.className.split(/\s+/).filter(function (c) { return c && c.indexOf(family + "-") !== 0; });
    if (value) keep.push(family + "-" + value);
    var next = keep.join(" ");
    if (el.className !== next) el.className = next;
  }

  // BUDDY: the creature that stands for one agent. Colour says who made the model, the hat or glasses its job, the mood what it does now.
  function buddy(maker, role, mood, small) {
    var b = h("span.buddy" + (small ? ".small" : ""), {"aria-hidden": "true"});
    b.innerHTML = ART.buddy;
    set(b, "b", tone(maker)); set(b, "r", role === "reviewer" ? "reviewer" : "builder"); set(b, "mood", mood || "think");
    return b;
  }
  // a drawing of the workshop, by its name
  function art(name) {
    var a = h("span.art.a-" + name, {"aria-hidden": "true"});
    a.innerHTML = ART[name] || "";
    return a;
  }
  function makerBadge(maker, model) {
    return h("span.maker.m-" + tone(maker), h("i", (maker || "?").slice(0, 1)), maker || "Model", model ? h("span.mono", model) : null);
  }
  function pill(kind, text) { return h("span.pill." + kind, text); }
  var STATUS = {passed: ["ok", "done"], running: ["live", "working"], failed: ["bad", "failed"], stopped: ["warn", "stopped"], pending: ["dim", "to do"],
    done: ["ok", "finished"], idle: ["dim", "not started"], waiting: ["warn", "asleep"], yours: ["warn", "your turn"],
    partial: ["info", "in progress"], ready: ["info", "written"], planned: ["dim", "not written yet"]};
  function statusPill(s) { var x = STATUS[s] || ["info", s]; return pill(x[0], x[1]); }
  function navigation() {
    var header = document.getElementById("app-header");
    if (!header) return;
    var path = location.pathname, params = new URLSearchParams(location.search);
    var project = path.startsWith("/p/") ? decodeURIComponent(path.slice(3)) : params.get("project");
    var session = params.get("session"), suffix = session ? "?session=" + encodeURIComponent(session) : "";
    var logPath = "/logs" + (project ? "?project=" + encodeURIComponent(project) : suffix);
    var nav = h("nav.app-nav", {"aria-label": "Main navigation"});
    [["Workspace", "/workspace" + suffix, "panels", path === "/workspace"],
      ["Builds", "/", "layers", path === "/" || path.startsWith("/p/")],
      ["Logs", logPath, "pulse", path === "/logs"]].forEach(function (item) {
      var link = h("a", {"aria-current": item[3] ? "page" : null}, icon(item[2]), item[0]);
      link.href = item[1]; link.dataset.nav = item[0].toLowerCase(); add(nav, link);
    });
    var quick = document.getElementById("jump");
    var label = quick ? "Quick switch" : "Find build";
    var search = h("button.nav-search", {type:"button", "aria-label":label, "aria-haspopup":"dialog",
      "aria-keyshortcuts":"Control+k Meta+k", on:{click:function () {
        if (quick) quick.click(); else findBuild();
      }}}, icon("find"), h("span", label), h("kbd", /Mac/.test(navigator.platform) ? "⌘ K" : "Ctrl K"));
    if (!quick) document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k" &&
          !event.isComposing && !document.querySelector("dialog[open]")) {
        event.preventDefault(); search.click();
      }
    });
    var themes = h("details.theme-control");
    var toggle = h("summary", {"aria-label":"Appearance", title:"Appearance"});
    var menu = h("div.nav-appearance", {role:"group", "aria-label":"Appearance"}, h("strong", "Appearance"));
    ["light", "dark", "system"].forEach(function (mode) {
      var name = mode === "system" ? "Use system setting" : mode === "light" ? "Light" : "Dark";
      add(menu, h("button.theme-choice", {type:"button", "data-theme-choice":mode},
        icon(mode === "system" ? "display" : mode === "dark" ? "moon" : "sun"), name, icon("ok")));
    });
    themes.append(toggle, menu);
    document.addEventListener("pointerdown", function (e) {
      if (!themes.contains(e.target)) themes.open = false;
    });
    document.addEventListener("focusin", function (e) {
      if (!themes.contains(e.target)) themes.open = false;
    });
    themes.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { themes.open = false; toggle.focus(); e.stopPropagation(); }
    });
    fill(header, h("a.app-logo", {href:"/workspace", "aria-label":"Lintel workspace"},
      icon("lintel"), h("span", "Lintel")), nav, search, themes);
  }
  function findBuild() {
    var query = h("input", {type:"search", placeholder:"Search builds or folders", "aria-label":"Search builds"});
    var results = h("div.nav-matches", h("p", "Loading builds…"));
    var dialog = show("Quick switch", "Find a build", query, results);
    query.focus();
    query.addEventListener("keydown", function (event) {
      var first = results.querySelector("a");
      if (first && event.key === "Enter") { event.preventDefault(); first.click(); }
      if (first && event.key === "ArrowDown") { event.preventDefault(); first.focus(); }
    });
    results.addEventListener("keydown", function (event) {
      if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
      event.preventDefault();
      var next = event.key === "ArrowDown" ? event.target.nextElementSibling : event.target.previousElementSibling;
      (next || query).focus();
    });
    get("/api/projects").then(function (data) {
      if (!dialog.open || !query.isConnected) return;
      if (!data) { fill(results, "Builds unavailable. Try again."); return; }
      function filter() {
        var term = query.value.trim().toLowerCase();
        var found = data.projects.filter(function (p) {
          return [projectName(p), p.workspace, p.branch, p.id].join(" ").toLowerCase().includes(term);
        });
        fill(results, found.length ? found.map(function (p) {
          var link = h("a", h("span", projectName(p)), statusPill(p.status));
          link.href = "/p/" + encodeURIComponent(p.id);
          return link;
        }) : "No matching builds.");
      }
      query.addEventListener("input", filter);
      filter();
    });
  }
  function theme() {
    var root = document.documentElement, system = matchMedia("(prefers-color-scheme: dark)");
    var control = document.querySelector(".theme-control");
    if (!control) return;
    var toggle = control.querySelector("summary");
    function apply(mode) {
      root.dataset.preference = mode;
      root.dataset.theme = mode === "system" ? (system.matches ? "dark" : "light") : mode;
      fill(toggle, icon(mode === "system" ? "display" : mode === "light" ? "sun" : "moon"));
      control.querySelectorAll("button").forEach(function (button) {
        button.setAttribute("aria-pressed", String(button.dataset.themeChoice === mode));
      });
    }
    apply(root.dataset.preference || root.dataset.theme);
    system.addEventListener("change", function () {
      if (root.dataset.preference === "system") apply("system");
    });
    control.addEventListener("click", function (event) {
      var button = event.target.closest("[data-theme-choice]");
      if (!button) return;
      var mode = button.dataset.themeChoice;
      document.cookie = "room=" + mode + "; path=/; max-age=31536000; samesite=lax";
      apply(mode); control.open = false; toggle.focus();
    });
  }
  // the one dialog: a title, and whatever the caller built from text
  function show(eyebrow, title) {
    var d = document.getElementById("m-text");
    fill(document.getElementById("m-text-e"), eyebrow); fill(document.getElementById("m-text-t"), title);
    var body = fill(document.getElementById("m-text-b"));
    for (var i = 2; i < arguments.length; i++) add(body, arguments[i]);
    if (!d.open && d.showModal) d.showModal();
    body.scrollTop = 0;
    return d;
  }
  function dialogs() {
    Array.prototype.forEach.call(document.querySelectorAll("dialog"), function (d) {
      // "close" comes later (in Chromium with the next frame); "shut" says at once that the page closed it
      d.addEventListener("click", function (e) { if (e.target === d || (e.target.closest && e.target.closest("[data-close]"))) { d.close(); d.dispatchEvent(new Event("shut")); } });
    });
  }
  function confetti() {
    if (still()) return;
    var box = h("div.confetti", {"aria-hidden": "true"});
    for (var i = 0; i < 36; i++) add(box, h("i.c" + (i % 5), {style: "--x:" + (Math.random() * 100).toFixed(1) + "vw;--d:" + (Math.random() * .6).toFixed(2) + "s;--r:" + Math.round(Math.random() * 360) + "deg"}));
    document.body.appendChild(box);
    setTimeout(function () { box.remove(); }, 2600);
  }

  window.HW = {$: function (id) { return document.getElementById(id); }, icon: icon, h: h, add: add, fill: fill, money: money, span: span, ago: ago, clock: clock,
    count: count, thousands: thousands, nameOf: nameOf, tone: tone, get: get, still: still, set: set, buddy: buddy, art: art, makerBadge: makerBadge, pill: pill,
    projectName: projectName, readableName: readableName, statusPill: statusPill, confetti: confetti, SVG: SVG, show: show};
  navigation(); theme(); dialogs();
})();
