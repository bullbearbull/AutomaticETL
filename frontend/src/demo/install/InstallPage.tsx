import { useState } from 'react';
import { Button, Icon, VisuallyHidden } from '../../components/index.ts';
import { appCopy } from '../../copy/common.ts';
import { PROJECT_URL } from '../config.ts';
import { installCopy } from './copy.ts';
import styles from './InstallPage.module.css';
import {
  INSTALLERS,
  OPEN_SCREEN_COMMAND,
  PIP_INSTALL_COMMAND,
  RELEASES_URL,
  installerUrl,
  installersFor,
  platformOf,
  type Platform,
} from './installers.ts';

/** The demo page, next to this one on the demo site. */
const DEMO_PAGE = './';

function visitorPlatform(): Platform {
  const data = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData;
  return platformOf(navigator.userAgent, data?.platform);
}

function CommandRow({ label, command, note }: Readonly<{ label: string; command: string; note?: string }>) {
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const copy = async () => {
    try {
      // Browsers leave out navigator.clipboard on a plain-HTTP page that is not localhost.
      if (!navigator.clipboard) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(command);
      setCopyState('copied');
    } catch {
      setCopyState('failed');
    }
  };
  let message = '';
  if (copyState === 'copied') message = installCopy.now.copied;
  else if (copyState === 'failed') message = installCopy.now.copyFailed;
  return (
    <li className={styles.step}>
      <span className={styles.stepLabel}>{label}</span>
      <div className={styles.commandRow}>
        <code className={styles.command}>{command}</code>
        <Button onPress={() => void copy()} aria-label={`${label}: ${installCopy.now.copy}`}>
          {installCopy.now.copy}
        </Button>
      </div>
      <output className={styles.copyState} data-tone={copyState}>
        {copyState === 'copied' ? <Icon name="check" /> : null}
        {message}
      </output>
      {note ? <p className={styles.note}>{note}</p> : null}
    </li>
  );
}

function ExternalLink({ href, children }: Readonly<{ href: string; children: string }>) {
  return (
    <a className={styles.external} href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <Icon name="external" />
      <VisuallyHidden>{installCopy.more.newWindow}</VisuallyHidden>
    </a>
  );
}

/**
 * The demo site's install page: how to get AutoETL onto one's own computer,
 * what the installed version adds, and the way back to the demo.
 */
export function InstallPage() {
  const installers = installersFor(visitorPlatform(), INSTALLERS);
  return (
    <div className={styles.shell}>
      <header className={styles.topBar}>
        <a className={styles.appName} href={DEMO_PAGE}>
          {appCopy.name}
        </a>
        <a className={styles.back} href={DEMO_PAGE}>
          {installCopy.backToDemo}
        </a>
      </header>
      <main className={styles.main}>
        <h1 className={styles.title}>{installCopy.title}</h1>
        <p className={styles.lead}>{installCopy.lead}</p>

        <section className={styles.section} aria-labelledby="installers">
          <h2 id="installers">{installCopy.installers.heading}</h2>
          {installers.length === 0 ? (
            <p>{installCopy.installers.coming}</p>
          ) : (
            <>
              <div className={styles.downloads}>
                {installers.map((installer, index) => (
                  <a
                    key={installer.file}
                    className={index === 0 ? styles.primaryLink : styles.secondaryLink}
                    href={installerUrl(installer.file)}
                  >
                    {installCopy.installers.download[installer.platform]}
                  </a>
                ))}
              </div>
              <p className={styles.note}>{installCopy.installers.checksum}</p>
            </>
          )}
        </section>

        <section className={styles.section} aria-labelledby="now">
          <h2 id="now">{installCopy.now.heading}</h2>
          <p>{installCopy.now.needs}</p>
          <ol className={styles.steps}>
            <CommandRow label={installCopy.now.install} command={PIP_INSTALL_COMMAND} />
            <CommandRow label={installCopy.now.open} command={OPEN_SCREEN_COMMAND} note={installCopy.now.openNote} />
          </ol>
        </section>

        <section className={styles.section} aria-labelledby="compare">
          <h2 id="compare">{installCopy.compare.heading}</h2>
          <div className={styles.tableScroll}>
            <table className={styles.table}>
              <caption className={styles.caption}>{installCopy.compare.caption}</caption>
              <thead>
                <tr>
                  {installCopy.compare.columns.map((name) => (
                    <th key={name || 'blank'} scope="col">
                      {name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {installCopy.compare.rows.map(([what, demo, installed]) => (
                  <tr key={what}>
                    <th scope="row">{what}</th>
                    <td>{demo}</td>
                    <td>{installed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className={styles.section} aria-labelledby="try-first">
          <h2 id="try-first">{installCopy.tryFirst.heading}</h2>
          <p>{installCopy.tryFirst.text}</p>
          <p>
            <a className={styles.primaryLink} href={DEMO_PAGE}>
              {installCopy.tryFirst.link}
            </a>
          </p>
        </section>

        <ul className={styles.more}>
          <li>
            <ExternalLink href={RELEASES_URL}>{installCopy.more.releases}</ExternalLink>
          </li>
          <li>
            <ExternalLink href={PROJECT_URL}>{installCopy.more.source}</ExternalLink>
          </li>
        </ul>
      </main>
    </div>
  );
}
