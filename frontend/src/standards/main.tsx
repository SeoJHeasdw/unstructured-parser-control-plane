import '../ui';
import '../app.css';
import '../shell.css';
import React from 'react';
import { createRoot } from 'react-dom/client';
import StandardsShell from './StandardsShell';

createRoot(document.getElementById('root')!).render(<React.StrictMode><StandardsShell /></React.StrictMode>);
