// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Home (board 02): hero with the circuit-trace art, then three numbered cards. Static.
import { Icon, LinkButton, Text, type IconName } from '../../ui';
import { useStatus } from '../../lib/queries';
import circuitArt from './assets/circuit-art.png';
import css from './HomePage.module.css';

interface Step {
  n: string;
  icon: IconName;
  title: string;
  text: string;
  points: readonly string[];
  to: '/connectors' | '/chat' | '/circuits';
  cta: string;
}

const STEPS: readonly Step[] = [
  {
    n: '01', icon: 'plug', title: 'Set up connectors', to: '/connectors', cta: 'Set up connectors',
    text: 'Connectors link node-wire to the systems you already use, from Epic FHIR and Cerner to Slack, Google Drive and any HTTP API.',
    points: [
      'Add a named config with each system’s URL and credentials',
      'Test the connection before you rely on it',
      'Keep separate configs per tenant, like sandbox and default',
    ],
  },
  {
    n: '02', icon: 'message-circle-more', title: 'Try them in Chat', to: '/chat', cta: 'Open chat',
    text: 'Describe what you need in plain language and an AI agent picks the right connector actions to do it.',
    points: [
      'Read records, upload files or post messages',
      'See every connector call, with its input and output',
      'Retry a failed call right from the conversation',
    ],
  },
  {
    n: '03', icon: 'network', title: 'Build and run circuits', to: '/circuits', cta: 'Open circuits',
    text: 'wire-kit turns a repeatable task into a circuit: connector steps on a canvas that run in order, every time.',
    points: [
      'Drag in connectors and choose an action for each',
      'Pass results between steps and add simple conditions',
      'Run it on demand and see exactly where anything fails',
    ],
  },
];

export default function HomePage() {
  const repo = useStatus().data?.repo ?? 'https://github.com/AOT-Technologies/node-wire';
  return (
    <div className={css.page}>
      <section className={css.hero} aria-labelledby="hero-title">
        <div className={css.copy}>
          <h1 id="hero-title" className={css.title}>Wire anything.<br />Watch it run.</h1>
          <p className={css.lede}>Open-source connectors for healthcare and enterprise systems, ready to try in one place.</p>
          <div>
            <a className={css.github} href={repo} target="_blank" rel="noreferrer" data-control="">View on GitHub</a>
          </div>
        </div>
        <img className={css.art} src={circuitArt} alt="" width={858} height={640} decoding="async" />
      </section>
      <section aria-label="How it works">
        <ol className={css.cards}>
          {STEPS.map((s) => (
            <li key={s.n} className={css.card}>
              <div className={css.cardHead}>
                <span className={css.badge}><Icon name={s.icon} size={24} /></span>
                <span className={css.num} aria-hidden="true">{s.n}</span>
              </div>
              <h2 className={css.cardTitle}>{s.title}</h2>
              <Text role="body" tone="fg2">{s.text}</Text>
              <ul className={css.points}>
                {s.points.map((p) => (
                  <li key={p}><Icon name="check" size={16} /><span>{p}</span></li>
                ))}
              </ul>
              <div className={css.cta}>
                <LinkButton to={s.to} variant="primary">{s.cta}</LinkButton>
              </div>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
