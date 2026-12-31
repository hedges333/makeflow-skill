// Negative fixture: clean Airbnb React TSX patterns triggering zero Semgrep findings.
import React from 'react';
import DOMPurify from 'dompurify';

interface RowItem {
  id: string;
  label: string;
}

interface BoardProps {
  rows: RowItem[];
  rawMarkup: string;
}

interface BoardState {
  items: RowItem[];
}

export class SafeTsBoard extends React.Component<BoardProps, BoardState> {
  constructor(props: BoardProps) {
    super(props);
    this.state = { items: [] };
  }

  addItem(entry: RowItem): void {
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
