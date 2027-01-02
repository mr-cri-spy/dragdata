/*
 * A library for one DataGram workspace, with a class for each of its types. DataGram wrote it: do not edit it, but load it
 * again when the types change. It needs Java 17 or later and nothing else. Put it in src/main/java/datagram/.
 *
 *     import datagram.DataGramClient.DataGram;  // and each type that you use
 *
 *     DataGram dg = new DataGram();  // reads DATAGRAM_TOKEN, and DATAGRAM_URL if the address is not in this file
 *
 * Keep the token out of your code. Whoever has it can read the workspace.
 */
package datagram;

import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.LinkedList;
import java.util.List;
import java.util.Map;
import java.util.NoSuchElementException;
import java.util.Optional;
import java.util.function.BiFunction;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import java.util.stream.StreamSupport;

public final class DataGramClient {
  private DataGramClient() {}

  /** What DataGram refused, and why. The status is the HTTP status, or 0 if there was no answer. */
  public static final class DataGramException extends RuntimeException {
    private static final long serialVersionUID = 1L;
    private final int status;
    DataGramException(String message, int status, Throwable cause) { super(message, cause); this.status = status; }
    DataGramException(String message) { this(message, 0, null); }
    public int status() { return status; }
  }

  /** A day counted from today, in a condition: {@code new Days(-30)} is thirty days ago. */
  public record Days(int fromToday) {}

  /** A time of a day. The offset is null where the data does not say which time zone it means. */
  public record Moment(LocalDateTime local, ZoneOffset offset) {
    public static Moment of(LocalDateTime local) { return new Moment(local, null); }
    public static Moment of(OffsetDateTime there) { return new Moment(there.toLocalDateTime(), there.getOffset()); }
    /** The same with the offset that you know it has, if the data does not say one. */
    public OffsetDateTime at(ZoneOffset otherwise) { return local.atOffset(offset == null ? otherwise : offset); }
    static Moment read(String said) {
      try {
        return of(OffsetDateTime.parse(said));
      } catch (DateTimeParseException none) {
        return of(LocalDateTime.parse(said));
      }
    }
    @Override public String toString() { return DateTimeFormatter.ISO_LOCAL_DATE_TIME.format(local) + (offset == null ? "" : offset.getId()); }
  }

  public static final class Condition {
    final Map<String, Object> said;
    Condition(Map<String, Object> said) { this.said = said; }
  }

  /** What a condition can be about, and what it is compared with: a number property with any {@code Number}, also a plain 100. */
  public abstract static class Asked<A> {
    abstract Map<String, Object> about();

    /** Any comparison that DataGram knows, such as {@code near} for a place. */
    public Condition cond(String op, Object value) {
      Map<String, Object> out = about();
      out.put("op", op);
      if (value instanceof Days days) out.put("days_from_today", days.fromToday());
      else if (!op.equals("is_set") && !op.equals("is_empty")) out.put("value", value);
      return new Condition(out);
    }
    public Condition eq(A value) { return cond("eq", value); }
    public Condition eq(Days value) { return cond("eq", value); }
    public Condition ne(A value) { return cond("ne", value); }
    public Condition ne(Days value) { return cond("ne", value); }
    public Condition gt(A value) { return cond("gt", value); }
    public Condition gt(Days value) { return cond("gt", value); }
    public Condition gte(A value) { return cond("gte", value); }
    public Condition gte(Days value) { return cond("gte", value); }
    public Condition lt(A value) { return cond("lt", value); }
    public Condition lt(Days value) { return cond("lt", value); }
    public Condition lte(A value) { return cond("lte", value); }
    public Condition lte(Days value) { return cond("lte", value); }
    public Condition oneOf(Collection<? extends A> values) { return cond("in", values); }
    public Condition noneOf(Collection<? extends A> values) { return cond("not_in", values); }
  }

  /** A property of a type, for conditions, sorting and sums. It holds a V. */
  public static class Prop<V, A> extends Asked<A> {
    final String name;
    final String kind;
    Prop(String name, String kind) { this.name = name; this.kind = kind; }
    @Override Map<String, Object> about() { return map("property", name); }
    public Condition isSet() { return cond("is_set", null); }
    public Condition isEmpty() { return cond("is_empty", null); }
    public Condition like(String shape) { return cond("like", shape); }
  }

  /**
   * A value that DataGram works out for each record of one question, with a formula as on the Ontology page:
   * {@code Worked.number("overdue", "total(Invoice, amount, due < today())")}.
   */
  public static final class Worked<V, A> extends Prop<V, A> {
    final String formula;
    private Worked(String name, String formula, String kind) { super(name, kind); this.formula = formula; }
    public static Worked<BigDecimal, Number> number(String name, String formula) { return new Worked<>(name, formula, "decimal"); }
    public static Worked<LocalDate, LocalDate> day(String name, String formula) { return new Worked<>(name, formula, "date"); }
    public static Worked<String, String> text(String name, String formula) { return new Worked<>(name, formula, "text"); }
    public static Worked<Boolean, Boolean> yesNo(String name, String formula) { return new Worked<>(name, formula, "boolean"); }
    /** The value of a record that was read with it, or null if it cannot be known. */
    @SuppressWarnings("unchecked")
    public V of(Row record) {
      if (!record.values$.containsKey(name)) throw new NoSuchElementException(name + " was not worked out for this record. Say workOut before it is read");
      return (V) made(kind, record.values$.get(name));
    }
  }

  /** How many records of one link a record has. */
  public static final class Count extends Asked<Number> {
    private final String linkId;
    Count(String linkId) { this.linkId = linkId; }
    @Override Map<String, Object> about() { return map("link_type_id", linkId); }
  }

  /** A link of a type, which leads to records of another one. */
  public static final class Link<S extends Row> {
    final String linkId;
    final String typeId;
    final boolean back;
    Link(String linkId, String typeId, boolean back) { this.linkId = linkId; this.typeId = typeId; this.back = back; }
    /** How many there are, in a condition. Not for a link with details. */
    public Count count() { return new Count(linkId); }
  }

  /** A type of the workspace, as in {@code dg.objects(Invoice.kind)}. */
  public static final class Kind<R extends Row> {
    final String typeId;
    final String name;
    final String key;
    final Map<String, String> kinds;
    final BiFunction<Client, Map<String, Object>, R> make;
    Kind(String typeId, String name, String key, String[] kinds, BiFunction<Client, Map<String, Object>, R> make) {
      this.typeId = typeId;
      this.name = name;
      this.key = key;
      this.make = make;
      this.kinds = new LinkedHashMap<>();
      for (int i = 0; i < kinds.length; i += 2) this.kinds.put(kinds[i], kinds[i + 1]);
    }
    @Override public String toString() { return name; }
  }

  /** A file that a record holds, such as a signed contract. */
  public static final class AttachedFile {
    private static final Pattern STORED = Pattern.compile("(.+) \\[(at_[0-9a-z]+)\\]", Pattern.DOTALL);
    private final Row record;
    private final String name;
    private final String fileId;
    AttachedFile(Row record, String said) {
      Matcher m = STORED.matcher(said);
      boolean stored = m.matches();
      this.record = record;
      this.name = stored ? m.group(1) : said;
      this.fileId = stored ? m.group(2) : null;
    }
    public String name() { return name; }
    /** Empty where the property names a file that was never attached. */
    public Optional<String> fileId() { return Optional.ofNullable(fileId); }
    /** The file itself, 10 MB at most. */
    public byte[] read() {
      if (fileId == null) throw new DataGramException(name + " is only a name, no file was attached");
      return record.client$.send("GET", "objects/" + part(record.kind$.typeId) + "/" + part(record.objectId()) + "/files/" + part(fileId), null);
    }
    @Override public String toString() { return name; }
  }

  /** A file to give to an action, 10 MB at most. */
  public static final class NewFile {
    final String name;
    final byte[] content;
    public NewFile(String name, byte[] content) { this.name = name; this.content = content.clone(); }
    public static NewFile of(Path path) throws IOException { return new NewFile(path.getFileName().toString(), Files.readAllBytes(path)); }
    @Override public String toString() { return name; }
  }

  /**
   * A record as it was read. A property is null where the record has no value, or one that is not what its type says, such as
   * "to follow" for an amount: those are in {@code objectUnreadable()}, as they were written.
   */
  public abstract static class Row {
    final Client client$;
    final Kind<?> kind$;
    private final Map<String, Object> said$;
    private final Map<String, Object> values$;
    Row(Client client, Kind<?> kind, Map<String, Object> said) {
      client$ = client;
      kind$ = kind;
      said$ = said;
      values$ = object(said.get("values"));
    }
    public final String objectId() { return (String) said$.get("id"); }
    public final String objectTitle() { return (String) said$.get("title"); }
    public final Map<String, String> objectUnreadable() {
      Map<String, String> out = new LinkedHashMap<>();
      if (said$.get("unreadable") != null) object(said$.get("unreadable")).forEach((k, v) -> out.put(k, String.valueOf(v)));
      return Collections.unmodifiableMap(out);
    }
    /** The records that a link leads to from this one. */
    public final <S extends Row> Records<S> linked(Link<S> link) { return client$.objects(kind$, List.of(objectId())).to(link); }

    @SuppressWarnings("unchecked")
    final <T> T read$(String name) {
      if (!values$.containsKey(name)) throw new NoSuchElementException(name + " was not among the properties that were asked for");
      String kind = kind$.kinds.get(name);
      Object v = values$.get(name);
      if (v != null && kind.equals("file")) return (T) new AttachedFile(this, (String) v);
      if (v != null && kind.equals("list of file")) return (T) list(v).stream().map(x -> new AttachedFile(this, (String) x)).toList();
      return (T) made(kind, v);
    }
    @Override public final boolean equals(Object other) { return other instanceof Row row && row.objectId().equals(objectId()); }
    @Override public final int hashCode() { return objectId().hashCode(); }
    @Override public final String toString() { return kind$ + " " + objectTitle(); }
  }

  /** One group of a sum. The name is null for the records without a value to split by. */
  public record Group<V>(String name, V value, long records) {}

  /** The groups that DataGram shows, 50 at most, and how many more there are. The warning is null if there is nothing to say. */
  public record Groups<V>(List<Group<V>> groups, long hidden, String warning) implements Iterable<Group<V>> {
    @Override public Iterator<Group<V>> iterator() { return groups.iterator(); }
  }

  /** The value of a metric now: a BigDecimal, a LocalDate or a Moment. {@code leftOut} says how many records it could not use, and why. */
  public record Metric(Object value, long records, Map<String, Long> leftOut, String warning, Groups<Object> groups) {}

  /** An action that was asked for. A person decides, so it is "waiting" at first. "possible" is the answer to a check. */
  public record Run(String id, String action, String status, String objectId) {}

  /** Some records and what to give as {@code after} for the next ones. There are no more when that is null. */
  public record Page<R>(List<R> records, String next) {}

  /** What is different among watched records. {@code records} are all of them now. A record is gone when it no longer meets the conditions, was removed, or may no longer be seen. */
  public record Change<R>(List<R> records, List<R> added, List<R> changed, List<R> gone) {}

  /** A change to one of several lists that are watched together. */
  public static final class News {
    private final Records<?> records;
    private final Change<?> change;
    private News(Records<?> records, Change<?> change) { this.records = records; this.change = change; }

    /** The change, if it is one to these records. */
    @SuppressWarnings("unchecked")
    public <R extends Row> Optional<Change<R>> about(Records<R> asked) { return asked == records ? Optional.of((Change<R>) change) : Optional.empty(); }
  }

  public enum Every { HOUR, DAY, WEEK, MONTH, QUARTER, YEAR }

  /**
   * Some records of a type. Nothing is read until they are looped over, counted or added up, and each call gives a new set, so
   * one can be kept and narrowed down in several ways.
   */
  public static final class Records<R extends Row> implements Iterable<R> {
    private final Client client;
    private final Kind<R> kind;
    private final List<Map<String, Object>> steps;
    private final List<String> ids;
    private final Map<String, Object> among;
    private final List<String> columns;
    private final Map<String, Object> sort;
    private final Map<String, Object> split;
    private final boolean fixed;
    private final List<Map<String, Object>> worked;

    Records(Client client, Kind<R> kind, List<Map<String, Object>> steps, List<String> ids, Map<String, Object> among, List<String> columns,
            Map<String, Object> sort, Map<String, Object> split, boolean fixed, List<Map<String, Object>> worked) {
      this.client = client;
      this.kind = kind;
      this.steps = steps;
      this.ids = ids;
      this.among = among;
      this.columns = columns;
      this.sort = sort;
      this.split = split;
      this.fixed = fixed;
      this.worked = worked;
    }
    private Records<R> with(List<String> onlyIds, List<String> read, Map<String, Object> sorted, Map<String, Object> groups) {
      return new Records<>(client, kind, steps, onlyIds, among, read, sorted, groups, fixed, worked);
    }
    private Map<String, Object> query() {
      Map<String, Object> out = map("steps", steps);
      if (ids != null) out.put("ids", ids);
      if (among != null) out.put("among", among);
      if (!worked.isEmpty()) out.put("worked_out", worked);
      return out;
    }
    private Map<String, Object> reading() {
      Map<String, Object> out = query();
      if (columns != null) out.put("columns", Stream.concat(columns.stream(), worked.stream().filter(w -> kind.typeId.equals(w.get("object_type_id"))).map(w -> w.get("name"))).toList());
      out.putAll(sort);
      return out;
    }

    // ---------------------------------------------------------- which ones
    /** Those that meet every one of the conditions. */
    public Records<R> where(Condition... conditions) {
      if (conditions.length == 0) return this;
      Map<String, Object> last = new LinkedHashMap<>(steps.get(steps.size() - 1));
      List<Object> all = new ArrayList<>(last.containsKey("conditions") ? list(last.get("conditions")) : List.of());
      for (Condition c : conditions) all.add(c.said);
      last.put("conditions", all);
      List<Map<String, Object>> now = new ArrayList<>(steps.subList(0, steps.size() - 1));
      now.add(last);
      return new Records<>(client, kind, now, ids, among, columns, sort, split, fixed, worked);
    }
    /** What these are linked to, each record once. The details are conditions on what is in between, for a link with details. */
    public <S extends Row> Records<S> to(Link<S> link, Condition... details) {
      Map<String, Object> step = map("object_type_id", link.typeId);
      step.put("link", link.linkId);
      if (link.back) step.put("back", true);
      if (details.length > 0) step.put("details", Arrays.stream(details).map(c -> c.said).toList());
      List<Map<String, Object>> now = new ArrayList<>(steps);
      now.add(step);
      return new Records<>(client, client.kind(link), now, ids, among, null, Map.of(), Map.of(), false, worked);
    }
    /** Those that are in this set or in the other, each record once. At most 20 sets can be joined, one after the other. */
    public Records<R> union(Records<R> other) { return joined("union", other); }
    /** Those that are in both. */
    public Records<R> intersect(Records<R> other) { return joined("intersect", other); }
    /** Those that are in this set and not in the other. */
    public Records<R> subtract(Records<R> other) { return joined("subtract", other); }
    private Records<R> joined(String op, Records<R> other) {
      List<Map<String, Object>> start = List.of(map("object_type_id", kind.typeId));
      boolean goesOn = among != null && among.get("op").equals(op) && steps.equals(start) && ids == null;
      List<Object> sets = new ArrayList<>(goesOn ? list(among.get("sets")) : List.of(query()));
      sets.add(other.query());
      Map<String, Object> all = map("op", op);
      all.put("sets", sets);
      return new Records<>(client, kind, start, null, all, columns, sort, split, fixed, worked);
    }
    /**
     * Work these out for each record, 10 at most in one question. Then conditions, sorting, sums and groups can use them too, and
     * {@code value.of(record)} gives them. For the records of one type, not of an interface.
     */
    public Records<R> workOut(Worked<?, ?>... values) {
      List<Map<String, Object>> now = new ArrayList<>(worked);
      for (Worked<?, ?> v : values) {
        Map<String, Object> one = map("object_type_id", kind.typeId);
        one.put("name", v.name);
        one.put("formula", v.formula);
        one.put("type", v.kind);
        now.add(one);
      }
      return new Records<>(client, kind, steps, ids, among, columns, sort, split, fixed, now);
    }
    /** Read only these properties, which is quicker. */
    public Records<R> select(Prop<?, ?>... props) { return with(ids, Arrays.stream(props).map(p -> p.name).toList(), sort, split); }
    /** Records without a value come last. In a long list each page then takes as long as the whole. */
    public Records<R> orderBy(Prop<?, ?> prop) { return ordered(prop, false); }
    public Records<R> orderByDescending(Prop<?, ?> prop) { return ordered(prop, true); }
    private Records<R> ordered(Prop<?, ?> prop, boolean descending) {
      Map<String, Object> by = map("sort", prop.name);
      by.put("descending", descending);
      return with(ids, columns, by, split);
    }

    /**
     * Read them as they all are when the reading starts, whatever changes meanwhile. At most 100,000 records, within 10 minutes. In
     * a sort order this is also quicker, because the list is sorted once.
     */
    public Records<R> fixed() { return asFixed(true); }
    private Records<R> asFixed(boolean on) { return new Records<>(client, kind, steps, ids, among, columns, sort, split, on, worked); }

    // ---------------------------------------------------------- reading them
    /**
     * Up to {@code size} records, 1,000 at most, from the start or after what the last page gave as {@code next}. A page can have fewer
     * records than you asked for and still not be the last one.
     */
    public Page<R> page(int size, String after) {
      Map<String, Object> ask = reading();
      ask.put("size", size);
      if (fixed) ask.put("fixed", true);
      if (after != null) ask.put("after", after);
      Map<String, Object> got = client.ask("POST", "objects", ask);
      return new Page<>(list(got.get("objects")).stream().map(o -> kind.make.apply(client, object(o))).toList(), (String) got.get("next"));
    }
    @Override public Iterator<R> iterator() { return new Reading(Integer.MAX_VALUE); }
    public Stream<R> stream() { return StreamSupport.stream(spliterator(), false); }

    private final class Reading implements Iterator<R> {
      private int left;
      private String after;
      private boolean more = true;
      private Iterator<R> here = Collections.emptyIterator();
      Reading(int most) { left = most; }
      @Override public boolean hasNext() {
        while (left > 0 && !here.hasNext() && more) {
          Page<R> page = page(Math.min(1000, left), after);
          here = page.records().iterator();
          after = page.next();
          more = after != null;
        }
        return left > 0 && here.hasNext();
      }
      @Override public R next() {
        if (!hasNext()) throw new NoSuchElementException();
        left--;
        return here.next();
      }
    }
    /** The first {@code n} of them. */
    public List<R> take(int n) {
      List<R> out = new ArrayList<>();
      (n > 1000 ? this : asFixed(false)).new Reading(n).forEachRemaining(out::add);
      return out;
    }
    public Optional<R> first() { return take(1).stream().findFirst(); }
    /** The one with this key, such as an invoice number. */
    public Optional<R> get(Object key) {
      if (kind.key == null) throw new DataGramException(kind + " has no key that this token can see");
      return where(new Prop<Object, Object>(kind.key, "text").cond("eq", key)).first();
    }
    /** The one among these with this DataGram id, as in {@code objectId()}. After a link they are looked through one by one. */
    public Optional<R> withId(String objectId) {
      if (steps.size() > 1) return stream().filter(r -> r.objectId().equals(objectId)).findFirst();
      return ids == null || ids.contains(objectId) ? with(List.of(objectId), columns, sort, split).first() : Optional.empty();
    }

    /**
     * Waits for changes to these records, 1,000 at most, and gives each one, usually within a second. The first is what there is now,
     * all of it as {@code added}. What changes and changes back at once is not seen. While DataGram cannot be reached the waiting
     * goes on, up to a minute at a time. It ends when you leave the loop or interrupt the thread.
     */
    public Iterable<Change<R>> watch() { return changes(client.watch(List.of(this), null)); }
    /** The same, but DataGram is asked only every so often, every 2 seconds at most. */
    public Iterable<Change<R>> watch(Duration every) { return changes(client.watch(List.of(this), every)); }
    private Iterable<Change<R>> changes(Iterable<News> all) {
      return () -> {
        Iterator<News> news = all.iterator();
        return new Iterator<>() {
          @Override public boolean hasNext() { return news.hasNext(); }
          @Override public Change<R> next() { return news.next().about(Records.this).orElseThrow(); }
        };
      };
    }

    private listening listen() { return new listening(); }
    /** One of the lists that are watched together, and what it was like last. */
    private final class listening {
      private Object seen;
      private Map<String, R> before = Map.of();

      Map<String, Object> ask() {
        Map<String, Object> ask = reading();
        if (seen != null) ask.put("seen", seen);
        return ask;
      }
      News look(Map<String, Object> got) {
        Map<String, R> now = new LinkedHashMap<>();
        for (Object o : list(got.get("objects"))) {
          R row = kind.make.apply(client, object(o));
          now.put(row.objectId(), row);
        }
        List<R> added = new ArrayList<>(), changed = new ArrayList<>(), gone = new ArrayList<>();
        now.forEach((id, row) -> {
          Row was = before.get(id);
          if (was == null) added.add(row);
          else if (!was.said$.equals(((Row) row).said$)) changed.add(row);
        });
        before.forEach((id, row) -> { if (!now.containsKey(id)) gone.add(row); });
        seen = got.get("mark");
        before = now;
        return new News(Records.this, new Change<>(List.copyOf(now.values()), added, changed, gone));
      }
    }

    // ---------------------------------------------------------- adding them up
    private Map<String, Object> added(String aggregate, Prop<?, ?> prop, Integer percentile) {
      Map<String, Object> ask = query();
      ask.put("aggregate", aggregate);
      if (prop != null) ask.put("property", prop.name);
      if (percentile != null) ask.put("percentile", percentile);
      ask.putAll(split);
      return client.ask("POST", "aggregate", ask);
    }
    @SuppressWarnings("unchecked")
    private <T> T one(String aggregate, Prop<?, ?> prop, String gives, Integer percentile) {
      if (!split.isEmpty()) throw new DataGramException("These are split into groups. Use the methods that start with groups");
      Map<String, Object> got = added(aggregate, prop, percentile);
      if (got.get("warning") != null && prop != null) throw new DataGramException(got.get("warning") + ". Narrow the records down, or split them");
      return (T) made(gives, got.get("value"));
    }
    public long count() { return this.<Long>one("count", null, "integer", null); }
    /** The total, or null if no record has a value. Amounts in more than one currency are refused. */
    public BigDecimal sum(Prop<? extends Number, ?> prop) { return one("sum", prop, "decimal", null); }
    public BigDecimal avg(Prop<? extends Number, ?> prop) { return one("avg", prop, "decimal", null); }
    public <V> V min(Prop<V, ?> prop) { return one("min", prop, prop.kind, null); }
    public <V> V max(Prop<V, ?> prop) { return one("max", prop, prop.kind, null); }
    /** The value that so many of a hundred are at or below. 50 is the median. */
    public BigDecimal percentile(Prop<? extends Number, ?> prop, int percentile) { return one("percentile", prop, "decimal", percentile); }
    /** The day or time in the middle of all of them, by their distance, or null if no record has one. */
    public <V> V avgTime(Prop<V, ?> prop) { return one("avg", prop, prop.kind, null); }
    /** The same as percentile for a day or a time. */
    public <V> V percentileTime(Prop<V, ?> prop, int percentile) { return one("percentile", prop, prop.kind, percentile); }
    /** How many different values there are. */
    public long different(Prop<?, ?> prop) { return this.<Long>one("count_distinct", prop, "integer", null); }

    /** Put them into groups by a value. Then the methods that start with groups give what each of them adds up to. */
    public Records<R> split(Prop<?, ?> prop) { return with(ids, columns, sort, map("group_by", prop.name)); }
    /** By dates, such as a group for each month. */
    public Records<R> split(Prop<?, ?> prop, Every every) { return more(prop, "group_every", every.name().toLowerCase(java.util.Locale.ROOT)); }
    /** By quarters or years that start in this month, such as 4 for April. */
    public Records<R> split(Prop<?, ?> prop, Every every, int yearStarts) {
      Records<R> out = split(prop, every);
      out.split.put("year_starts", yearStarts);
      return out;
    }
    /** By bands of a number, from each of these up to the next. */
    public Records<R> splitBands(Prop<?, ?> prop, List<? extends Number> bands) { return more(prop, "group_bands", bands); }
    /** By steps of a number that are all of one width. */
    public Records<R> splitSteps(Prop<?, ?> prop, Number width) { return more(prop, "group_width", width); }
    private Records<R> more(Prop<?, ?> prop, String how, Object value) {
      Records<R> out = split(prop);
      // DataGram reads these as numbers, not as a text that keeps every digit.
      out.split.put(how, value instanceof List<?> all ? all.stream().map(x -> new Bare((Number) x)).toList() : value instanceof Number n ? new Bare(n) : value);
      return out;
    }

    private <V> Groups<V> grouped(String aggregate, Prop<?, ?> prop, String gives) {
      if (split.isEmpty()) throw new DataGramException("Say first what to split by, with split");
      return DataGramClient.groups(gives, added(aggregate, prop, null));
    }
    public Groups<Long> groupsCount() { return grouped("count", null, "integer"); }
    public Groups<BigDecimal> groupsSum(Prop<? extends Number, ?> prop) { return grouped("sum", prop, "decimal"); }
    public Groups<BigDecimal> groupsAvg(Prop<? extends Number, ?> prop) { return grouped("avg", prop, "decimal"); }
    public <V> Groups<V> groupsMin(Prop<V, ?> prop) { return grouped("min", prop, prop.kind); }
    public <V> Groups<V> groupsMax(Prop<V, ?> prop) { return grouped("max", prop, prop.kind); }
    public Groups<Long> groupsDifferent(Prop<?, ?> prop) { return grouped("count_distinct", prop, "integer"); }
  }

  /** What an action is asked with. Nothing is sent before {@code ask} or {@code check}. */
  public abstract static class Asking<A extends Asking<A>> {
    private final Client client$;
    private final String action$;
    private final Row record$;
    private final Map<String, Object> given$ = new LinkedHashMap<>();
    final Map<String, Map<NewFile, String>> files$ = new LinkedHashMap<>();  // that DataGram has, while it is not known whether the action took them
    private String key$;
    Asking(Client client, String action, Row record) { client$ = client; action$ = action; record$ = record; }
    @SuppressWarnings("unchecked")
    final A give$(String name, Object value) {
      files$.remove(name);
      if (value == null) given$.remove(name);
      else given$.put(name, value);
      return (A) this;
    }
    /** A name of your own for this one, so that a program that tries again after a lost connection does not ask twice. */
    @SuppressWarnings("unchecked")
    public final A key(String key) { key$ = key; return (A) this; }
    /** Ask for it. A person approves it before anything changes, and reads why. */
    public final Run ask(String why) { return send$(why, false); }
    /** Try the inputs and the checks, and keep nothing. */
    public final Run check(String why) { return send$(why, true); }
    private Run send$(String why, boolean checkOnly) {
      return client$.sent(List.of(this), checkOnly, () -> {
        Map<String, Object> ask = said$(why);
        ask.remove("action");
        ask.put("check_only", checkOnly);
        return client$.asked(client$.ask("POST", "actions/" + part(action$), ask));
      });
    }
    /** It is sent once, also if the program has to ask again after a lost connection. */
    private String sent$(String name, NewFile file) {
      Map<NewFile, String> sent = files$.computeIfAbsent(name, x -> new LinkedHashMap<>());
      if (!sent.containsKey(file)) sent.put(file, client$.give(action$, file));
      return sent.get(file);
    }
    private Map<String, Object> said$(String why) {
      Map<String, Object> given = new LinkedHashMap<>(given$);
      given$.forEach((name, value) -> {
        if (value instanceof NewFile file) given.put(name, sent$(name, file));
        else if (value instanceof Collection<?> all && all.stream().anyMatch(x -> x instanceof NewFile))
          given.put(name, all.stream().map(x -> x instanceof NewFile file ? sent$(name, file) : x).toList());
      });
      Map<String, Object> ask = map("action", action$);
      ask.put("object_id", record$ == null ? null : record$.objectId());
      ask.put("parameters", given);
      ask.put("why", why);
      ask.put("key", key$);
      return ask;
    }
  }

  /** The connection to one workspace. It can be used by several threads. */
  public static class Client {
    private final Map<String, Kind<?>> types = new LinkedHashMap<>();
    private final String version;
    private final String base;
    private final String token;
    private final Duration timeout;
    // A redirect would send the token to wherever it points.
    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).followRedirects(HttpClient.Redirect.NEVER)
        .connectTimeout(Duration.ofSeconds(30)).build();

    Client(String token, String url, Duration timeout, String known, String version, List<Kind<?>> types) {
      this.token = first(token, System.getenv("DATAGRAM_TOKEN")).strip();
      this.timeout = timeout;
      this.version = version;
      types.forEach(t -> this.types.put(t.typeId, t));
      if (this.token.isEmpty()) throw new DataGramException("Set DATAGRAM_TOKEN to a token of the workspace");
      String at = first(url, System.getenv("DATAGRAM_URL"), known).replaceAll("/+$", "");
      URI to = null;
      try {
        to = URI.create(at);
      } catch (IllegalArgumentException wrong) { /* said below */ }
      boolean here = to != null && to.getHost() != null && List.of("localhost", "127.0.0.1", "[::1]").contains(to.getHost());
      if (to == null || to.getHost() == null || !("https".equals(to.getScheme()) || "http".equals(to.getScheme()) && here))
        throw new DataGramException("Set DATAGRAM_URL to the address of DataGram. It starts with https://, so that nobody on the way can read the token");
      base = at + "/api/dg/v1/";
    }
    private static String first(String... said) {
      for (String s : said) if (s != null && !s.isBlank()) return s;
      return "";
    }

    final byte[] send(String method, String path, Map<String, Object> body) {
      return send(method, path, "application/json", body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(Json.write(body)));
    }
    private byte[] send(String method, String path, String type, HttpRequest.BodyPublisher body) {
      HttpRequest ask = HttpRequest.newBuilder(URI.create(base + path)).timeout(timeout)
          .header("authorization", "Bearer " + token).header("content-type", type).header("accept", "application/json")
          .header("user-agent", "datagram-client/" + (version.isEmpty() ? "0" : version))
          .method(method, body).build();
      HttpResponse<byte[]> answer;
      try {
        answer = http.send(ask, HttpResponse.BodyHandlers.ofByteArray());
      } catch (IOException exc) {
        throw new DataGramException("DataGram could not be reached: " + exc, 0, exc);
      } catch (InterruptedException exc) {
        Thread.currentThread().interrupt();
        throw new DataGramException("The thread was interrupted while DataGram was asked", 0, exc);
      }
      if (answer.statusCode() != 200) throw new DataGramException(why(answer), answer.statusCode(), null);
      return answer.body();
    }
    private static String why(HttpResponse<byte[]> answer) {
      try {
        Object said = object(Json.read(answer.body())).get("detail");
        if (said instanceof String text) return text;
        if (said instanceof List<?> parts) {  // which part of the request is wrong
          List<String> out = new ArrayList<>();
          for (Object x : parts) {
            List<Object> at = list(object(x).get("loc"));
            out.add(String.join(".", at.subList(Math.min(1, at.size()), at.size()).stream().map(String::valueOf).toList()) + ": " + object(x).get("msg"));
          }
          return String.join("; ", out);
        }
      } catch (RuntimeException notJson) { /* it is not an answer of DataGram */ }
      return "DataGram answered " + answer.statusCode();
    }
    final Map<String, Object> ask(String method, String path, Map<String, Object> body) {
      byte[] raw = send(method, path, body);
      try {
        return object(Json.read(raw));
      } catch (RuntimeException exc) {
        throw new DataGramException("DataGram gave an answer that cannot be read", 0, exc);
      }
    }
    @SuppressWarnings("unchecked")
    final <S extends Row> Kind<S> kind(Link<S> link) { return (Kind<S>) types.get(link.typeId); }

    /** The records of a type. */
    public final <R extends Row> Records<R> objects(Kind<R> kind) { return objects(kind, null); }
    /** Those among them with these DataGram ids. */
    public final <R extends Row> Records<R> objects(Kind<R> kind, List<String> ids) {
      return new Records<>(this, kind, List.of(map("object_type_id", kind.typeId)), ids, null, null, Map.of(), Map.of(), false, List.of());
    }
    /**
     * Waits for changes to several lists, 20 at most, over one connection. Each is as with {@link Records#watch()}:
     * {@code for (News n : dg.watch(late, held)) n.about(late).ifPresent(change -> ...)}.
     */
    public final Iterable<News> watch(Records<?>... lists) { return watch(List.of(lists), null); }
    /** The same, but DataGram is asked only every so often, every 2 seconds at most, or at once where that is null. */
    public final Iterable<News> watch(List<? extends Records<?>> lists, Duration every) {
      List<Records<?>> all = List.copyOf(lists);
      return () -> new watching(all, every == null ? 5000 : Math.max(2000, every.toMillis()), every == null ? Math.min(25, timeout.toSeconds() / 2) : 0);
    }

    private final class watching implements Iterator<News> {
      private final List<Records<?>.listening> lists = new ArrayList<>();
      private final long every;
      private final long held;  // seconds that an answer may take
      private long wait = 0;
      private final List<News> next = new LinkedList<>();
      watching(List<Records<?>> all, long every, long held) {
        for (Records<?> one : all) lists.add(one.listen());
        this.every = every;
        this.held = held;
      }
      @Override public boolean hasNext() {
        while (next.isEmpty()) {
          if (lists.isEmpty()) return false;
          try {
            Thread.sleep(wait);
          } catch (InterruptedException ended) {
            Thread.currentThread().interrupt();
            return false;
          }
          Map<String, Object> ask = map("lists", lists.stream().map(x -> x.ask()).toList());
          if (held > 0) ask.put("wait", held);
          try {
            hear(ask("POST", "watch/many", ask));
          } catch (DataGramException exc) {
            if (exc.status() != 0 && exc.status() != 429 && exc.status() < 500) throw exc;
            wait = Math.min(60_000, Math.max(every, wait) * 2);
          }
        }
        return true;
      }
      private void hear(Map<String, Object> got) {
        List<Object> said = list(got.get("lists"));
        for (Object x : said) {
          Map<String, Object> one = object(x);
          if (one.get("problem") != null) throw new DataGramException(String.valueOf(one.get("problem")), ((Number) one.get("status")).intValue(), null);
        }
        for (int n = 0; n < said.size(); n++) if (object(said.get(n)).get("objects") != null) next.add(lists.get(n).look(object(said.get(n))));
        wait = !Boolean.TRUE.equals(got.get("held")) ? every : next.isEmpty() ? 0 : 500;
      }
      @Override public News next() {
        if (!hasNext()) throw new NoSuchElementException();
        return next.remove(0);
      }
    }

    /** What became of an action that was asked for: waiting, applied, rejected, undone or withdrawn. */
    public final Run run(String runId) { return asked(ask("GET", "runs/" + part(runId), null)); }
    /** Whether the types changed since this library was written. */
    public final boolean changed() { return !version.equals(ask("GET", "ontology", null).get("version")); }

    /** Ask for all of these actions, 20 at most, or for none if one is refused: {@code together("why", actions.pay(a), actions.pay(b))}. */
    public final List<Run> together(String why, Asking<?>... asks) { return together(List.of(asks), why, false); }
    /** Try all of them, one after the other, and keep nothing. */
    public final List<Run> checkTogether(String why, Asking<?>... asks) { return together(List.of(asks), why, true); }
    private List<Run> together(List<Asking<?>> asks, String why, boolean checkOnly) {
      if (asks.isEmpty()) return List.of();
      return sent(asks, checkOnly, () -> {
        List<Object> said = new ArrayList<>();
        for (Asking<?> one : asks) said.add(one.said$(why));
        Map<String, Object> ask = map("asks", said);
        ask.put("check_only", checkOnly);
        return list(ask("POST", "batch", ask).get("runs")).stream().map(r -> asked(object(r))).toList();
      });
    }
    /** Not one of Java's own, whose name a type of the workspace could have. */
    interface sending<T> { T send(); }
    /** What was sent, and the files forgotten once it is certain what became of them. */
    final <T> T sent(List<? extends Asking<?>> asks, boolean checkOnly, sending<T> how) {
      T out;
      try {
        out = how.send();
      } catch (DataGramException exc) {
        if (exc.status() != 0 && exc.status() < 500) asks.forEach(a -> a.files$.clear());
        throw exc;
      }
      if (!checkOnly) asks.forEach(a -> a.files$.clear());
      return out;
    }
    final String give(String action, NewFile file) {
      byte[] raw = send("POST", "actions/" + part(action) + "/files?filename=" + part(file.name), "application/octet-stream", HttpRequest.BodyPublishers.ofByteArray(file.content));
      return (String) object(Json.read(raw)).get("value");
    }

    final Run asked(Map<String, Object> got) {
      return new Run((String) got.get("id"), (String) got.get("action"), (String) got.get("status"), (String) got.get("object_id"));
    }
    private Map<String, Object> function(String name, Object[] given) {
      Map<String, Object> inputs = new LinkedHashMap<>();
      for (int i = 0; i < given.length; i += 2) if (given[i + 1] != null) inputs.put((String) given[i], given[i + 1]);
      return ask("POST", "functions/" + part(name), map("inputs", inputs));
    }
    @SuppressWarnings("unchecked")
    final <T> T value(String name, String gives, Object... given) { return (T) made(gives, function(name, given).get("value")); }
    final <R extends Row> List<R> rows(String name, Kind<R> kind, Object... given) {
      List<String> ids = list(function(name, given).get("records")).stream().map(r -> (String) object(r).get("id")).toList();
      Map<String, R> found = new LinkedHashMap<>();
      for (int i = 0; i < ids.size(); i += 1000)  // so many can be asked for at once
        objects(kind, ids.subList(i, Math.min(ids.size(), i + 1000))).forEach(r -> found.put(r.objectId(), r));
      return ids.stream().filter(found::containsKey).map(found::get).toList();
    }
    final Metric metric(String name) {
      Map<String, Object> got = ask("GET", "metrics/" + part(name), null);
      Map<String, Long> left = new LinkedHashMap<>();
      object(got.get("left_out")).forEach((k, v) -> left.put(k, ((Number) v).longValue()));
      return new Metric(numberOrDay(got.get("value")), ((Number) got.get("objects_used")).longValue(), left, (String) got.get("warning"), groups(null, got));
    }
  }

  // ------------------------------------------------------------ values
  private static Map<String, Object> map(String name, Object value) {
    Map<String, Object> out = new LinkedHashMap<>();
    out.put(name, value);
    return out;
  }
  @SuppressWarnings("unchecked")
  private static Map<String, Object> object(Object v) { return (Map<String, Object>) v; }
  @SuppressWarnings("unchecked")
  private static List<Object> list(Object v) { return (List<Object>) v; }
  private static String part(String v) { return URLEncoder.encode(v, StandardCharsets.UTF_8).replace("+", "%20"); }

  /** A value as it came, as what its property says it is. */
  private static Object made(String kind, Object v) {
    if (v == null) return null;
    if (kind.startsWith("list of ")) return list(v).stream().map(x -> made(kind.substring(8), x)).toList();
    return switch (kind) {
      case "decimal", "number", "currency" -> new BigDecimal(String.valueOf(v));
      case "integer" -> {
        try {
          yield new BigDecimal(String.valueOf(v)).setScale(0, RoundingMode.UNNECESSARY).longValueExact();
        } catch (ArithmeticException exc) {
          throw new DataGramException(v + " is too large for a long", 0, exc);
        }
      }
      case "date" -> LocalDate.parse((String) v);
      case "datetime" -> Moment.read((String) v);
      default -> v;
    };
  }
  /** What a saved metric gives, which does not say its kind: a number, a day, or a time. */
  private static Object numberOrDay(Object v) {
    if (v == null) return null;
    String said = String.valueOf(v);
    try {
      return new BigDecimal(said);
    } catch (NumberFormatException exc) {
      return said.contains("T") ? Moment.read(said) : LocalDate.parse(said);
    }
  }
  @SuppressWarnings("unchecked")
  private static <V> Groups<V> groups(String kind, Map<String, Object> got) {
    List<Group<V>> out = new ArrayList<>();
    if (got.get("groups") != null)
      for (Object g : list(got.get("groups"))) {
        Object value = object(g).get("value");
        out.add(new Group<>((String) object(g).get("group"), (V) (kind == null ? numberOrDay(value) : made(kind, value)), ((Number) object(g).get("objects")).longValue()));
      }
    return new Groups<>(Collections.unmodifiableList(out), got.get("groups_hidden") instanceof Number n ? n.longValue() : 0, (String) got.get("warning"));
  }

  /** A number that is sent as a number. */
  private record Bare(Number number) {}

  /** Just enough JSON for the answers of DataGram. A number becomes a BigDecimal, so that no digit is lost. */
  private static final class Json {
    private final String text;
    private int at = 0;
    private Json(String text) { this.text = text; }

    static Object read(byte[] raw) {
      Json json = new Json(new String(raw, StandardCharsets.UTF_8));
      Object out = json.value();
      if (json.peek() != 0) throw json.wrong();
      return out;
    }
    private IllegalArgumentException wrong() { return new IllegalArgumentException("Not JSON at " + at); }
    private char peek() {
      while (at < text.length() && " \t\r\n".indexOf(text.charAt(at)) >= 0) at++;
      return at < text.length() ? text.charAt(at) : 0;
    }
    private boolean skip(char c) {
      if (peek() != c) return false;
      at++;
      return true;
    }
    private void must(char c) { if (!skip(c)) throw wrong(); }

    private Object value() {
      char c = peek();
      if (c == '"') return string();
      if (skip('{')) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (skip('}')) return out;
        do {
          if (peek() != '"') throw wrong();
          String name = string();
          must(':');
          out.put(name, value());
        } while (skip(','));
        must('}');
        return out;
      }
      if (skip('[')) {
        List<Object> out = new ArrayList<>();
        if (skip(']')) return out;
        do out.add(value()); while (skip(','));
        must(']');
        return out;
      }
      int from = at;
      while (at < text.length() && ",]} \t\r\n".indexOf(text.charAt(at)) < 0) at++;
      String said = text.substring(from, at);
      return switch (said) {
        case "null" -> null;
        case "true" -> true;
        case "false" -> false;
        default -> new BigDecimal(said);
      };
    }
    private String string() {
      StringBuilder out = new StringBuilder();
      for (at++; ; at++) {
        if (at >= text.length()) throw wrong();
        char c = text.charAt(at);
        if (c == '"') {
          at++;
          return out.toString();
        }
        if (c != '\\') {
          out.append(c);
          continue;
        }
        if (++at >= text.length()) throw wrong();
        c = text.charAt(at);
        switch (c) {
          case 'n' -> out.append('\n');
          case 't' -> out.append('\t');
          case 'r' -> out.append('\r');
          case 'b' -> out.append('\b');
          case 'f' -> out.append('\f');
          case 'u' -> {
            if (at + 4 >= text.length()) throw wrong();
            out.append((char) Integer.parseInt(text.substring(at + 1, at + 5), 16));
            at += 4;
          }
          default -> out.append(c);
        }
      }
    }

    static String write(Object v) {
      StringBuilder out = new StringBuilder();
      write(v, out);
      return out.toString();
    }
    private static void write(Object v, StringBuilder out) {
      if (v == null || v instanceof Boolean || v instanceof Integer || v instanceof Long) out.append(v);
      else if (v instanceof Bare bare) out.append(plain(bare.number()));
      else if (v instanceof Row row) quote(row.objectId(), out);
      else if (v instanceof Double || v instanceof Float) out.append(plain((Number) v));
      else if (v instanceof Number n) quote(plain(n), out);  // as text, so that no digit is lost
      else if (v instanceof Map<?, ?> m) {
        String between = "{";
        for (Map.Entry<?, ?> e : m.entrySet()) {
          out.append(between);
          quote(String.valueOf(e.getKey()), out);
          out.append(':');
          write(e.getValue(), out);
          between = ",";
        }
        out.append(m.isEmpty() ? "{}" : "}");
      } else if (v instanceof Collection<?> all) {
        String between = "[";
        for (Object x : all) {
          out.append(between);
          write(x, out);
          between = ",";
        }
        out.append(all.isEmpty() ? "[]" : "]");
      } else quote(String.valueOf(v), out);  // also a day and a time, which write themselves as 2026-12-29
    }
    private static String plain(Number n) {
      try {
        return new BigDecimal(n.toString()).toPlainString();
      } catch (NumberFormatException exc) {
        throw new DataGramException(n + " is not a number that DataGram can take", 0, exc);
      }
    }
    private static void quote(String said, StringBuilder out) {
      out.append('"');
      for (int i = 0; i < said.length(); i++) {
        char c = said.charAt(i);
        if (c == '"' || c == '\\') out.append('\\').append(c);
        else if (c < 0x20 || c > 0x7e) out.append(String.format("\\%c%04x", 'u', (int) c));
        else out.append(c);
      }
      out.append('"');
    }
  }
