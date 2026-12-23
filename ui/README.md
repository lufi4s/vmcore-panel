# Panel UI

React with the [Astryx](https://github.com/meta/astryx) design system. Conventions are in `AGENTS.md`.

    npm ci
    npm run build     # writes ../panel/static/app, which is committed: the server needs no Node

Colours, type and component looks live in `src/theme/vmcore.ts`; `npm run build` compiles it.
Icons are Heroicons (`src/theme/icons.jsx` covers the ones Astryx draws itself); Lato and IBM Plex Mono are bundled, so the panel loads nothing from other sites.
