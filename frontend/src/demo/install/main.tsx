/**
 * Entry of the demo site's install page (install.html). A plain page: it
 * starts no engine and loads nothing but its own code and styles.
 */
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../../styles/tokens.css';
import '../../styles/base.css';
import { InstallPage } from './InstallPage.tsx';

const root = document.getElementById('root');
if (root) {
  createRoot(root).render(
    <StrictMode>
      <InstallPage />
    </StrictMode>,
  );
}
