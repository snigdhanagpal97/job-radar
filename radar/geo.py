"""US-only filter. Unknown or blank locations are kept (missing a role is worse than an extra row)."""
import re

US = re.compile(r"\b(united states|usa|u\.s\.|remote|AL|AK|AZ|AR|CA|CO|CT|DC|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|"
                r"MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|california|washington|"
                r"new york|texas|illinois|massachusetts|georgia|colorado|florida|north carolina|virginia|oregon|"
                r"pennsylvania|minnesota|ohio|michigan|arizona|new jersey|tennessee|missouri|utah|wisconsin|indiana|"
                r"maryland|connecticut|kentucky|arkansas|nebraska|iowa|seattle|san francisco|bay area|los angeles)\b")
FOREIGN = re.compile(r"\b(united kingdom|uk|england|london|germany|munich|berlin|france|paris|ireland|dublin|india|"
                     r"bangalore|bengaluru|hyderabad|mumbai|canada|toronto|vancouver|montreal|china|shanghai|beijing|"
                     r"hong kong|singapore|japan|tokyo|korea|seoul|australia|sydney|melbourne|netherlands|amsterdam|"
                     r"spain|madrid|barcelona|portugal|lisbon|poland|warsaw|israel|tel aviv|mexico|brazil|sao paulo|"
                     r"switzerland|zurich|sweden|stockholm|italy|milan|indonesia|jakarta|uae|dubai|emea|apac|latam|colombia|bogota|"
                     r"argentina|chile|peru|costa rica|philippines|manila|malaysia|thailand|vietnam|taiwan|south africa|"
                     r"egypt|saudi|qatar|turkey|istanbul|belgium|brussels|denmark|norway|finland|austria|czech|prague|"
                     r"hungary|romania|bulgaria|greece|new zealand|nigeria|kenya)\b", re.I)


def is_us(location: str | None) -> bool:
    loc = location or ""
    if not loc.strip():
        return True
    if US.search(loc) or re.search(r"(?i)united states|usa|remote", loc):
        return True
    return not FOREIGN.search(loc)
