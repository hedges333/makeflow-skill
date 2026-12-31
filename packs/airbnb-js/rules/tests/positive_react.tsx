// Positive fixture: intentionally triggers all 3 Airbnb React Semgrep rules in TSX.
import React from 'react';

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

export class UnsafeTsBoard extends React.Component<BoardProps, BoardState> {
  constructor(props: BoardProps) {
    super(props);
    this.state = { items: [] };
  }

  addItem(entry: RowItem): void {
    this.state.items.push(entry);
  }

  render() {
    const { rows, rawMarkup } = this.props;
    return (
      <section>
        <ul>
          {rows.map((row, idx) => (
            <li key={idx}>{row.label}</li>
          ))}
        </ul>
        <div dangerouslySetInnerHTML={{ __html: rawMarkup }} />
      </section>
    );
  }
}
