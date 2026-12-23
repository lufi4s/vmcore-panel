import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';
import './theme/vmcore.css';
import { createRoot } from 'react-dom/client';
import { Theme } from '@astryxdesign/core/theme';
import { vmcoreTheme } from './theme/vmcore.js';
import { App } from './App';

createRoot(document.getElementById('root')).render(<Theme theme={vmcoreTheme}><App /></Theme>);
