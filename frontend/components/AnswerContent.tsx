import { Fragment } from "react";

function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={i}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return <code key={i}>{part.slice(1, -1)}</code>;
    }
    return <Fragment key={i}>{part}</Fragment>;
  });
}

/** Render the small Markdown subset used by analysis answers as escaped React text. */
export default function AnswerContent({ text }: { text: string }) {
  const blocks = text.trim().split(/\n\s*\n/);
  return (
    <div className="answer-text answer-formatted">
      {blocks.filter(Boolean).map((block, index) => {
        const lines = block.split("\n");
        if (
          lines.length > 1 &&
          lines[0].trim().startsWith("|") &&
          /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[1])
        ) {
          const cells = (line: string) =>
            line
              .trim()
              .replace(/^\||\|$/g, "")
              .split("|")
              .map((cell) => cell.trim());
          const headings = cells(lines[0]);
          return (
            <div className="answer-table" key={index}>
              <table>
                <thead>
                  <tr>
                    {headings.map((cell, i) => (
                      <th key={i}>{inline(cell)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {lines
                    .slice(2)
                    .filter((line) => line.includes("|"))
                    .map((line, i) => (
                      <tr key={i}>
                        {cells(line).map((cell, j) => (
                          <td key={j}>{inline(cell)}</td>
                        ))}
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (lines.every((line) => /^\s*[-*]\s+/.test(line))) {
          return (
            <ul key={index}>
              {lines.map((line, i) => (
                <li key={i}>{inline(line.replace(/^\s*[-*]\s+/, ""))}</li>
              ))}
            </ul>
          );
        }
        if (/^#{1,4}\s/.test(block)) {
          return <h4 key={index}>{inline(block.replace(/^#{1,4}\s+/, ""))}</h4>;
        }
        return (
          <p key={index}>
            {lines.map((line, i) => (
              <Fragment key={i}>
                {i > 0 && <br />}
                {inline(line)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
