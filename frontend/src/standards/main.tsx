import React from 'react';
import { createRoot } from 'react-dom/client';
import StandardsShell from './StandardsShell';
import '../app.css';
import '../shell.css';

createRoot(document.getElementById('root')!).render(<React.StrictMode><StandardsShell /></React.StrictMode>);
