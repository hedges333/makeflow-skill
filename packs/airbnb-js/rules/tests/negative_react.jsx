// Negative fixture: clean Airbnb React JSX patterns triggering zero Semgrep findings.
import React from 'react';
import DOMPurify from 'dompurify';

export class SafeBoard extends React.Component {
  constructor(props) {
    super(props);
    this.state = { items: [] };
  }

  addItem(entry) {
    this.setState((prev) => ({
      items: [...prev.items, entry],
    }));
  }

  render() {
    const { rows, rawMarkup } = this.props;
    return (
      <section>
        <ul>
          {rows.map((row) => (
            <li key={row.id}>{row.label}</li>
          ))}
        </ul>
        <div dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(rawMarkup) }} />
      </section>
    );
  }
}
