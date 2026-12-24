"""A random setting for every new story, so that openings do not all look alike. Each category is used up
before one of its options comes round again."""
import random
from collections import Counter

_CATEGORIES = {
    "genre": """fairy tale; space adventure; treasure hunt; detective mystery; expedition to unknown lands;
        superhero story; time travel; underwater adventure; circus story; pirate voyage; inventor's workshop;
        nature and animal rescue; legend of old heroes; robot story; magic school; sports competition;
        music and dance adventure; cooking and baking adventure; postal journey with an important delivery;
        miniature world where everyone is tiny; giant world; dream journey; building project; festival story""",
    "place": """China; Japan; Persia; Egypt; Greece; Italy; Norway; Iceland; Scotland; Ireland; Spain;
        France; Portugal; Switzerland; Poland; Turkey; Morocco; Mali; Kenya; Ethiopia; Madagascar; India; Nepal;
        Mongolia; Korea; Thailand; Vietnam; Indonesia; Australia; New Zealand; Hawaii; Samoa; Peru; Bolivia;
        Brazil; Mexico; Cuba; Canada; Alaska; Greenland; Uzbekistan; Georgia; the Black Forest in Germany;
        the North Sea coast""",
    "era": """the stone age; the bronze age; ancient Egypt's time of pyramids; classical antiquity;
        the time of the Silk Road caravans; the early Middle Ages; the high Middle Ages; the late Middle Ages;
        the age of sailing ships; the Renaissance with its inventors; the baroque age of palaces;
        the age of steam engines; the time of the first balloons and flying machines; a hundred years ago;
        the time when grandma was little; today; twenty years from now; a hundred years in the future;
        a thousand years in the future; the age of dinosaurs (with people, just for fun);
        a once-upon-a-time that never was; the first day after a great magic woke up""",
    "scenery": """a floating market; a lighthouse; a tree house village; a desert oasis; a crystal cave;
        a mountain monastery; a harbour full of boats; a bamboo forest; a glacier; a volcano island;
        a coral reef; a rooftop garden; a night train; a great library; a windmill hill; a river of rafts;
        a lantern festival square; a snowy village; a jungle canopy; a space station; a cloud city;
        a salt lake; a mushroom meadow; an old clockmaker's street; a lotus pond; a canyon with rope bridges""",
    "friend": """a clumsy baby yak; a very polite crab; a little robot that collects buttons; an old tortoise
        with a map on its shell; a shy octopus; a chatty parrot; a fox who loves riddles; a tiny elephant; a
        moth with glowing wings; a goat that eats letters; a snow leopard cub; a walking teapot; a penguin
        postman; a hedgehog astronomer; a camel who is afraid of sand; an otter who juggles; a paper kite that
        can talk; a sleepy panda; a beetle strong as an ox; a cloud on a leash; a street musician's monkey; a
        firefly who is scared of the dark; a whale calf; a grandmother who can talk to birds; a young
        blacksmith; a lost little alien""",
    "thing": """a compass that points to whoever needs help; a paintbrush whose colours come alive; a flute
        that calls the wind; a lantern that shows yesterday; a pair of seven-mile sandals; a seed that grows
        overnight; a ball of red yarn that never ends; a mirror that speaks only in rhymes; a bell that stops
        time for a moment; a fan that makes snow; a map that redraws itself; a spoon that turns water into
        soup; a hat with a whole room inside; a stone that hums near secrets; a feather that writes by itself;
        a jar holding a tiny rainbow; a carpet that only flies when sung to; a key made of sugar; a telescope
        that sees into stories; a drum that makes rain; a shell that translates animal talk; a glove that
        grows plants""",
    "task": """return something that was lost; bring an important message in time; prepare a great feast;
        find out who paints the sky at night; help someone find their way home; build a bridge; win a friendly
        race; wake the spring; solve the puzzle of the missing colours; escort a very unusual parcel; learn a
        secret craft; organise a surprise party; discover where a river begins; repair the big clock; teach a
        grumpy neighbour to laugh; collect three rare sounds; rescue the harvest; find a new home for an
        animal family; put on a theatre play; follow strange footprints; fill the empty lanterns; make peace
        between two quarrelling villages""",
    "sky": """a misty morning; a hot summer noon; the golden hour before sunset; a starry night; the first
        snow; monsoon rain; a windy autumn day; a night with two shooting stars; cherry blossom time; the
        northern lights; a rainbow after a storm; harvest moon; a frosty sunrise; the longest day of the year;
        the shortest day of the year; a warm rainy afternoon; a day of thick fog; a full moon over water;
        dandelion season; a day when it rains flower petals""",
}
CATEGORIES = {name: [" ".join(o.split()) for o in options.split(";")] for name, options in _CATEGORIES.items()}


def draw(earlier: list[dict], rng: random.Random | None = None) -> dict[str, str]:
    """One option per category, chosen among those the earlier stories used least."""
    rng = rng or random.SystemRandom()
    premise = {}
    for name, options in CATEGORIES.items():
        used = Counter(p.get(name) for p in earlier)
        fewest = min(used[o] for o in options)
        premise[name] = rng.choice([o for o in options if used[o] == fewest])
    return premise
