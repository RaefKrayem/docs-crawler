/**
 * Text from the API with its search matches in <mark>. The API escapes the page text before
 * it adds the <mark> tags, so this is the one place the app inserts HTML. As a second guard,
 * any "<" that does not start a <mark> or </mark> tag is escaped again here.
 */
export function Marked({ html }: { html: string }) {
  const onlyMarks = html.replace(/<(?!\/?mark>)/g, "&lt;");
  return <span dangerouslySetInnerHTML={{ __html: onlyMarks }} />;
}
