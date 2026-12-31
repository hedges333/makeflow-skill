// Positive fixture: intentionally triggers all 3 Airbnb React Semgrep rules in JSX.
import React from 'react';

export class UnsafeBoard extends React.Component {
  constructor(props) {
    super(props);
    this.state = { items: [] };
  }

  addItem(entry) {
    this.state.items.push(entry);
    this.state.lastAdded = entry;
  }

  render() {
    const { rows, rawMarkup } = this.props;
    return (
      <section>
        <ul>
          {rows.map((row, index) => (
            <li key={index}>{row.label}</li>
          ))}
        </ul>
        <div dangerouslySetInnerHTML={{ __html: rawMarkup }} />
      </section>
    );
  }
}
