import { createContext } from 'react';

/**
 * True when AutoETL keeps the files it is given on this PC and shows them
 * again next time. The in-browser demo sets it to false: its files are gone
 * after a reload.
 */
export const KeepsFilesContext = createContext(true);
