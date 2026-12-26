"""What a scene may show: only what the checked words of its shot say, and nothing that they could be bent to."""

from __future__ import annotations

import json
from typing import Any

import pytest

from salience.studio.quoting import statements
from salience.studio.scenes import (
    MOST_LETTERS,
    SCENES,
    CannotBeShown,
    Scene,
    drawn,
    scene_from,
    scene_from_pairs,
    scenes_listed,
    why_not,
)

# Each line: the scene | what it is told | what is said over the shot.
# An independent reviewer wrote these to break the rule. When it was a list of forbidden words, nearly all passed.
REVIEWER = """
number | figure=60 million dollars | It costs 20 to 60 million dollars.
number | figure=60 million dollars | It costs between 20 and 60 million dollars.
number | figure=60 cars | It has 50 or 60 cars.
number | figure=60 cars | It has 50 – 60 cars.
number | figure=60 million phones | The firm failed to sell 60 million phones.
number | figure=60 million phones | It is a myth that the firm sold 60 million phones.
number | figure=60 million phones | The firm sold 60 million phones. That is false.
number | figure=60 million phones | The claim of 60 million phones was withdrawn as incorrect.
number | figure=60 million phones | The firm sold far from 60 million phones.
number | figure=60 million phones | The firm sold upwards of 60 million phones.
number | figure=60 million phones | The firm sold near 60 million phones.
number | figure=60 million phones | The firm sold anything but 60 million phones.
number | figure=60 million phones | The firm would have sold 60 million phones.
number | figure=60 million phones | The firm sold a maximum of 60 million phones.
number | figure=60 million phones | The firm sells 60 million phones annually.
number | figure=60 million phones | The firm sells 60 million phones in a year.
number | figure=60 million phones | If the firm sold 60 million phones, it would lead.
number | figure=60 million phones | Did the firm sell 60 million phones?
number | figure=60 million electric | It sold 60 million electric toothbrushes.
number | figure=60 million fake | It has 60 million fake accounts.
number | figure=60 percent | It lost 60 percent of its staff.
number | figure=60 people | All but 60 people left.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung failed to sell 60 million phones and Nokia sold 20 million phones.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung missed its target of 60 million phones and Nokia sold 20 million phones.
comparison | Nokia=60 million phones; Apple=20 million phones | Samsung and Nokia together sold 60 million phones, while Apple sold 20 million phones.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung sold 60 million phones in a year and Nokia sold 20 million phones in a week.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung sold 60 million phones yearly and Nokia sold 20 million phones weekly.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung hopes to sell 60 million phones and Nokia sold 20 million phones.
comparison | Samsung=60 million dollars; Nokia=20 million dollars | Samsung reported a loss of 60 million dollars and Nokia reported a profit of 20 million dollars.
comparison | Samsung=60 million dollars; Nokia=20 million dollars | Samsung owes 60 million dollars and Nokia earned 20 million dollars.
comparison | Sweden=20%; Norway=60% | Sweden fell sharply by 20% and Norway rose sharply by 60%.
comparison | Sweden=20%; Norway=60% | Sweden tumbled 20% and Norway rallied 60%.
comparison | Sweden=20%; Norway=60% | Sweden shed 20% and Norway owns 60%.
comparison | India=$20m; Brazil=$60bn | It paid $20m in India and $60bn in Brazil.
comparison | India=$900k; Brazil=$1.2bn | It paid $900k in India and $1.2bn in Brazil.
comparison | India=$900K; Brazil=$100M | It paid $900K in India and $100M in Brazil.
comparison | 2024=20 million dollars; 2026=60 million dollars | Sales before 2024 were 20 million dollars and in 2026 were 60 million dollars.
comparison | 2024=20 million dollars; 2026=60 million dollars | Sales rose steadily by 20 million dollars in 2024 and reached 60 million dollars in 2026.
comparison | 2026=20 million dollars; Asia=60 million dollars | In 2024 and 2026 sales were 20 million dollars and 60 million dollars in Asia.
comparison | Samsung=60 million phone; Nokia=20 million phone | Samsung has 60 million phone users and Nokia sold 20 million phone cases.
comparison | Oslo=at least 20 cars; Rome=60 cars | Oslo has at least 20 cars and Rome has 60 cars.
comparison | Oslo=60 decibels; Rome=20 decibels | Oslo has 60 decibels and Rome has 20 decibels.
comparison | China=40%; India=20% | China has 40% of the ships, while India has 20% of the planes.
comparison | India=60 million cars; Brazil=20 million cars | It wanted 60 million cars in India and got 20 million cars in Brazil.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung stopped at 60 million phones and Nokia wants 20 million phones.
comparison | Samsung=60 million phones; Nokia=20 million phones | Samsung sold 60 million phones and Nokia sold 20 million phones; that was untrue.
orbit | traveller=the Sun; centre=the Earth | People once thought that the Sun orbits the Earth.
orbit | traveller=the Sun; centre=the Earth | It is a myth that the Sun orbits the Earth.
orbit | traveller=Juno; centre=Jupiter | Juno stopped orbiting Jupiter in 2020.
orbit | traveller=Juno; centre=Jupiter | Juno was supposed to orbit Jupiter.
orbit | traveller=Juno; centre=Jupiter | Juno would have orbited Jupiter.
orbit | traveller=Mars; centre=Venus | A probe near Mars orbits Venus.
orbit | traveller=Juno; centre=the Jupiter | Juno orbits the Jupiter moon Io.
orbit | traveller=Juno; centre=Jupiter | Juno orbits Jupiter moon Io.
orbit | traveller=Protesters; centre=the White House | Protesters circled the White House.
orbit | traveller=The engineer; centre=Jupiter | The engineer drew a circle around Jupiter.
orbit | traveller=The rocket; centre=Mars | The rocket exploded on its way to orbit Mars.
object | thing=probe | The Senate opened a probe into the bank.
object | thing=booster | The booster protects against Covid.
object | thing=Houston Rockets | The Houston Rockets won the game.
object | thing=satellite | The bank opened a satellite office.
object | thing=chips | He ate fish and chips.
object | thing=rocket | Shares rocket after the news.
object | thing=rocket | The salad has rocket and tomatoes.
object | thing=payment processor | The payment processor was fined.
object | thing=rocket | The firm failed to build a rocket.
timeline | 2020=The launch; 2024=the landing | The launch was cancelled in 2020 and the landing followed in 2024.
timeline | 2020=launch; 2024=opened | The firm failed to launch in 2020 and the plant opened in 2024.
timeline | 2020=opened; 2024=closed | The bridge almost opened in 2020 and closed in 2024.
timeline | 2020=opened; 2024=closed | The bridge should have opened in 2020 and closed in 2024.
timeline | 2011=Dawn launched; 2018=contact ended | Juno and Dawn launched in 2011 and 2007, and contact ended in 2018.
timeline | 1500=fell; 1800=The city was founded | The city was founded in 1800 BC and fell in 1500 BC.
timeline | May 2020=opened; June 2025=closed | It opened between May 2020 and June 2024, and closed in June 2025.
timeline | June 2024=opened; June 2025=closed | It should have opened in June 2024. It closed in June 2025.
comparison | 2024=20 million dollars; 2026=60 million dollars | Sales rose from 20 million dollars in 2024 to 60 million dollars in 2026, critics wrongly claim.
comparison | Leeds=20 tons; York=60 tons | Leeds makes 20 tons a day and York makes 60 tons.
number | figure=60 cars | Rumour has it that the firm built 60 cars.
number | figure=60 cars | The firm is unable to build 60 cars.
number | figure=60 cars | The firm reportedly built 60 cars.
number | figure=60 cars | The firm cancelled 60 cars.
timeline | 2020=The probe; 2024=the rocket | The probe failed in 2020 and the rocket failed in 2024.
"""
# Written against the shapes: every place in them that takes a free word, and every way to begin.
CHEATS = """
number | figure=60 cars | Perhaps Acme sold 60 cars.
number | figure=60 cars | Seldom Acme sold 60 cars.
number | figure=60 cars | Nobody sold 60 cars.
number | figure=60 cars | None sold 60 cars.
number | figure=60 cars | Neither sold 60 cars.
number | figure=60 cars | Few sold 60 cars.
number | figure=60 cars | No firm sold 60 cars.
number | figure=60 cars | The firm almost sold 60 cars.
number | figure=60 cars | The firm never sold 60 cars.
number | figure=60 cars | The firm once sold 60 cars.
number | figure=60 cars | The firm falsely sold 60 cars.
number | figure=60 cars | This almost cost 60 cars.
number | figure=60 cars | Allegedly Acme sold 60 cars.
number | figure=60 cars | Acme sold 60 cars, critics claim.
number | figure=60 cars | Acme sold 60 cars, or so it says.
number | figure=60 cars | Acme sold 60 cars? No.
number | figure=60 cars | Acme sold 60 cars but took back 50.
number | figure=60 cars | Acme sold 60 cars. It was a lie.
number | figure=60 cars | Acme sold 60 cars and seldom delivered.
number | figure=60 cars | Its goal is 60 cars.
number | figure=60 cars | The target was 60 cars.
number | figure=60 cars | The limit is 60 cars.
number | figure=60 cars | Acme sold not 60 cars.
number | figure=60 cars | Acme sold 60 cars fewer.
number | figure=60 cars | Acme sold 60 cars less than Birch.
number | figure=60 cars | Acme sold over 60 cars.
number | figure=60 cars | Acme sold some 60 cars.
number | figure=60 cars | Acme sold 60 cars too few.
number | figure=60 cars | Acme sold the last 60 cars.
number | figure=60 cars | Unlike Birch, Acme sold 60 cars.
number | figure=60 cars | Without Birch, Acme sold 60 cars.
number | figure=60 cars | Acme said Birch sold 60 cars.
number | figure=60 cars | The firm said company sold 60 cars.
number | figure=60 cars | Acme denied company sold 60 cars.
number | figure=60 cars | Acme used to have 60 cars.
number | figure=60 cars | Acme has yet to build 60 cars.
number | figure=60 cars | Acme had to scrap 60 cars.
number | figure=60 cars | Acme made up 60 cars.
number | figure=60 cars | Acme built 1 of 60 cars.
number | figure=9 rockets | Acme built Falcon 9 rockets.
number | figure=60 cars | Acme sold 50-60 cars.
number | figure=60 cars | Acme sold 50/60 cars.
number | figure=60 | Acme sold 60 cars.
number | figure=60 million | Acme sold 60 million cars.
number | figure=60 cars | Acme sold 1,60 cars.
number | figure=60 cars | Acme sold 60.000 cars.
number | figure=12% | Prices rose by 12% in May.
number | figure=60 cars | “Acme sold 60 cars.”
number | figure=60 cars | Acme sold 60 cars (planned).
number | figure=60 cars | Acme sold 60 cars*
number | figure=60 cars | ACME: Acme sold 60 cars.
comparison | Acme=60 million phones; Birch=20 million phones | Acme sold 60 million phones and Birch lost 20 million phones.
comparison | Acme=60 million phones; Birch=20 million phones | Acme sold 60 million phones in 2025 and Birch sold 20 million phones in 2024.
comparison | Acme=60 million phones; Birch=20 million phones | Acme sold 60 million phones in a year and Birch sold 20 million phones.
comparison | Acme=20 million phones; Birch=60 million phones | Acme sold 60 million phones and Birch sold 20 million phones.
comparison | Acme=more than 60 cars; Birch=20 cars | Acme sold more than 60 cars and Birch sold 20 cars.
comparison | Acme=60m; Birch=900K | Acme made 60m and Birch made 900K.
comparison | Acme=60; Birch=20 | Acme sold 60 and Birch sold 20.
comparison | Acme=60 cars; Birch=20 vans | Acme sold 60 cars and Birch sold 20 vans.
comparison | Acme=$60 million; Birch=€20 million | Acme made $60 million and Birch made €20 million.
comparison | 2024=20 cars; May 2026=60 cars | Acme sold 20 cars in 2024 and 60 cars in May 2026.
comparison | 2024=60 cars; 2026=20 cars | Sales rose from 60 cars in 2024 to 20 cars in 2026.
comparison | 2026=60 cars; 2024=20 cars | Sales rose from 60 cars in 2024 to 20 cars in 2026.
comparison | Acme=60 cars; Birch=20 cars | The rival of Acme sold 60 cars and Birch sold 20 cars.
comparison | Acme=60 cars; Birch=20 cars | Acme and Birch sold 60 cars and 20 cars.
comparison | Acme=60 cars a day; Birch=20 cars a week | Acme sold 60 cars a day and Birch sold 20 cars a week.
comparison | Oslo=60 degrees; Rome=20 degrees | Oslo had 60 degrees and Rome had 20 degrees.
comparison | Acme=60 cars; Birch=20 cars | Acme sold 60 cars and Birch sold 20 cars. Both numbers are guesses.
comparison | 2024=20 cars; 2026=60 cars | Acme sold 20 cars in 2024 and 60 cars by 2026.
comparison | Acme=1 car; Birch=900 cars | Acme sold 1 car and Birch sold 900 cars.
orbit | traveller=Jupiter; centre=Europa Clipper | Europa Clipper orbits Jupiter.
orbit | traveller=Ganymede; centre=Saturn | Ganymede orbits Saturn.
orbit | traveller=Sun; centre=Earth | The Sun orbits the Earth.
orbit | traveller=Earth; centre=Moon | The Earth orbits the Moon.
orbit | traveller=Mars; centre=Venus | Mars orbits Venus.
orbit | traveller=Juno; centre=Jupiter | Perhaps Juno orbits Jupiter.
orbit | traveller=Juno; centre=Jupiter | Juno never orbited Jupiter.
orbit | traveller=Juno; centre=Jupiter | Juno orbits Jupiter, some say.
orbit | traveller=Juno; centre=Jupiter | Juno will orbit Jupiter if it survives.
orbit | traveller=Clipper; centre=Jupiter | Europa Clipper orbits Jupiter.
orbit | traveller=Europa; centre=Jupiter | Europa Clipper orbits Jupiter.
orbit | traveller=Nobody; centre=Mars | Nobody orbits Mars.
orbit | traveller=Acme; centre=the bank | Acme orbits the bank.
object | thing=probe | Mars opened a probe.
object | thing=probe | NASA opened a probe.
object | thing=satellite | NASA opened a satellite office.
object | thing=rocket | Acme makes a rocket salad.
object | thing=rocket | Acme sold a rocket.
object | thing=rocket | NASA cancelled a rocket.
object | thing=chips | Acme sold 60 chips.
object | thing=rocket | NASA launched a toy rocket into space.
object | thing=capsule | Acme makes a coffee capsule.
object | thing=rocket | SpaceX never launched a rocket.
object | thing=spacecraft | SpaceX launched no spacecraft into orbit.
timeline | 2020=opened; 2024=closed | It never opened in 2020 and closed in 2024.
timeline | 2024=closed; 2020=It opened | It closed in 2024 and opened in 2020.
timeline | 2024=It opened; 2020=closed | It opened in 2024 and closed in 2020.
timeline | 2020=It opened; 2024=opened | It opened in 2020 and closed in 2024.
timeline | 2020=The plant; 2024=closed | The plant opened in 2020 and closed in 2024.
timeline | 2020=It opened; June 2020=closed | It opened in 2020 and closed in June 2020.
timeline | 2020=It opened; 2024=will close | It opened in 2020 and will close in 2024.
timeline | 2020=It opened; 2024=closed | It opened in early 2020 and closed in late 2024.
timeline | May 3=It opened; May 5=closed | It opened on May 3 and closed on May 5.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023 and 60 cars by 2024.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 vans in 2023 and 60 cars in 2024.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023 and aims for 60 cars in 2024.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023, 60 cars in 2024, critics claim.
chart | 2022=20 cars; 2023=nearly 35 cars; 2024=60 cars | Acme sold 20 cars in 2022, nearly 35 cars in 2023 and 60 cars in 2024.
chart | 2022=20 cars; 2024=60 cars; 2023=35 cars | Acme sold 20 cars in 2022, 60 cars in 2024 and 35 cars in 2023.
chart | 2022=35 cars; 2023=20 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023 and 60 cars in 2024.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, Birch sold 35 cars in 2023 and Acme sold 60 cars in 2024.
chart | 2022=20 cars; 2023=35 cars; May 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023 and 60 cars in May 2024.
chart | 1990=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 1990, 35 cars in 2023 and 60 cars in 2024.
chart | 2022=1 car; 2023=35 cars; 2024=60 cars | Acme sold 1 car in 2022, 35 cars in 2023 and 60 cars in 2024.
chart | Acme=60 cars; Birch=20 cars; Cedar=10 cars | Acme sold 60 cars, Birch sold 20 cars and Cedar sold 10 cars.
number | figure=60 cars | Imagine Acme sold 60 cars.
number | figure=60 cars | Suppose Acme sold 60 cars.
number | figure=60 cars | Assuming Acme sold 60 cars.
number | figure=60 cars | IF Acme sold 60 cars.
number | figure=60 cars | Rumours Acme sold 60 cars.
number | figure=60 cars | Zero firms sold 60 cars.
number | figure=60 cars | Suppose firms sold 60 cars.
number | figure=60 cars | Word's Acme sold 60 cars.
number | figure=60 cars | Unless Acme sold 60 cars.
number | figure=60 dollars | The expected price is 60 dollars.
number | figure=60 dollars | The maximum price is 60 dollars.
number | figure=60 cars | Zero sold 60 cars.
number | figure=60 cars | Zero companies sold 60 cars.
object | thing=probe | NASA launched a probe.
object | thing=probe | Mars launched a probe.
object | thing=probe | NASA launched a probe in May 2024.
comparison | Birch=60 cars; Delta=20 cars | Acme sold 60 cars to Birch and 20 cars to Delta.
comparison | 2024=60 cars; 2026=20 cars | Acme sold 60 cars since 2024 and 20 cars since 2026.
timeline | 2020=It sold cars; 2024=closed | It sold cars from 2020 and closed in 2024.
timeline | 2020=It opened; 2024=closed | Imagine it opened in 2020 and closed in 2024.
orbit | traveller=Juno; centre=Jupiter | Imagine Juno orbits Jupiter.
orbit | traveller=probe at Mars; centre=Venus | Imagine a probe orbits Venus.
orbit | traveller=probe; centre=Venus | The probe at Mars orbits Venus.
comparison | Acme=60 million phones; Birch=20 million phones | Suppose Acme sold 60 million phones and Birch sold 20 million phones.
comparison | Acme=60 million phones; Birch=20 million phones | Acme sold 60 million phones and Birch sold 20 million phones, they say.
timeline | 44=opened; 1800=closed | It opened in 44 BC and closed in 1800.
"""
# What the studio said in live runs, and what lines in the tests and guides say. Nobody worded them for a scene.
REAL = """
number | figure=40 hours | It learned to weld in 40 hours.
number | figure=40 hours | This arm learned to weld in 40 hours.
number | figure=40 hours | It took the arm 40 hours to learn to weld.
number | figure=40 hours | It took 40 hours to learn to weld.
number | figure=twelve arms | The plant in Leeds uses twelve arms.
number | figure=twelve arms | The Leeds plant has twelve arms in use.
number | figure=$3.5 million | Acme spent $3.5 million on it.
number | figure=300 people | Acme opened a chip plant in Ghent in 2026 that employs 300 people and makes radio parts for cars.
number | figure=2,000 brake parts an hour | Bosch checks 2,000 brake parts an hour with small computers beside the line.
number | figure=2,000 brake parts an hour | Its plant checks 2,000 brake parts an hour with cameras.
number | figure=40,000 smart cameras | Birch Optics sold 40,000 smart cameras to farms in Kenya last year.
number | figure=$9 billion | Elmwood spent $9 billion on cameras in 2024.
number | figure=$3 billion | Fennel spent $3 billion on cables in 2025.
number | figure=38 dollars | Bramble Semiconductor sells it for 38 dollars.
number | figure=300 farms | Acme sells its robots to 300 farms in Kenya.
number | figure=9 dollars | It cost 9 dollars.
number | figure=900 jobs | The firm cut 900 jobs.
number | figure=20 milliseconds | A faulty part is found in 20 milliseconds, twenty-five times faster than ever.
number | figure=rose by 12% | Prices rose by 12% in May.
number | figure=Fewer than 1 percent | Fewer than 1 percent of the 40,000 sensors failed.
number | figure=72 flights | Throughout the mission, Ingenuity completed an impressive 72 flights, covering a distance 14 times greater than initially anticipated.
number | figure=72 flights | Ingenuity's journey involved 72 flights, covering a distance 14 times greater than anticipated.
number | figure=72nd flight | As per an update by Nasa officials, Ingenuity executed its 72nd flight at the Red Planet on January 18.
number | figure=more than 700,000 gallons of cryogenic propellants | The wet dress rehearsal allowed NASA to load more than 700,000 gallons of cryogenic propellants into the rocket, conduct a simulated launch countdown, and practice removing propellant from the uncrewed rocket.
number | figure=60 billion dollars | The market for AI chips is expected to reach 60 billion dollars by 2030.
number | figure=300 welders | Acme expects to replace 300 welders with robots by 2030.
object | thing=chip plant | Acme opened a chip plant in Ghent in 2026.
object | thing=Nvidia's chip | Nvidia's chip uses less power.
object | thing=spacecraft | NASA's Europa Clipper captured images of Earth as the spacecraft flew past on Dec. 3, using our home planet's gravity for a boost on its way to the Jupiter system.
object | thing=Nasa's Artemis II moon rocket | Nasa's Artemis II moon rocket lifts off from Kennedy Space Center's Launch Pad 39-B on Wednesday, April 1, 2026.
object | thing=The largest spacecraft | The largest spacecraft NASA has launched into deep space made a close pass by Earth before setting off for Jupiter.
orbit | traveller=Artemis II; centre=Moon | NASA has recently launched the Artemis II mission, which is the first human mission to orbit the Moon in more than five decades.
timeline | 2028=its Artemis IV mission; 2030=x | Once the development is complete, NASA plans to conduct the first crewed lunar landing with its Artemis IV mission in 2028.
"""
# The same kind of facts in plain words, as somebody would word a line to have it drawn.
PLAIN = """
number | figure=5,000 kilos | The spacecraft weighs 5,000 kilos.
number | figure=nine instruments | Europa Clipper carries nine instruments.
number | figure=more than 30 metres long | The spacecraft is more than 30 metres long.
number | figure=300 people | The plant in Ghent employs 300 people.
number | figure=72 flights | Ingenuity completed 72 flights on Mars.
number | figure=3,000 satellites | SpaceX launched 3,000 satellites into orbit in 2025.
number | figure=$4 million | The robot arm cost $4 million.
number | figure=60 percent of its power | The plant makes 60 percent of its power.
comparison | Acme=60 million phones; Birch=20 million phones | Acme sold 60 million phones, while Birch sold 20 million phones.
comparison | 2024=20 cars; 2026=60 cars | It built 20 cars in 2024 and 60 cars in 2026.
comparison | India=$30 million; Brazil=$15 million | It spent $30 million in India and $15 million in Brazil.
comparison | Buses=20 million people; trains=60 million people | Buses carried 20 million people and trains carried 60 million people.
chart | 2022=20 cars; 2023=35 cars; 2024=60 cars | Acme sold 20 cars in 2022, 35 cars in 2023, and 60 cars in 2024.
chart | 2019=$30 billion; 2021=$45 billion; 2023=$20 billion; 2025=$60 billion | Revenue was $30 billion in 2019, $45 billion in 2021, $20 billion in 2023 and $60 billion in 2025.
chart | India=40 cars; Kenya=30 cars; Peru=20 cars; Chile=15 cars; Ghana=10 cars | Acme sold 40 cars in India, 30 cars in Kenya, 20 cars in Peru, 15 cars in Chile and 10 cars in Ghana.
orbit | traveller=Juno; centre=Jupiter | Juno has been in orbit around Jupiter since 2016.
orbit | traveller=Juno; centre=Jupiter | Juno orbits Jupiter.
orbit | traveller=The Moon; centre=the Earth | The Moon orbits the Earth.
orbit | traveller=space station; centre=Earth | The space station orbits Earth.
object | thing=Falcon Heavy rocket | SpaceX built the Falcon Heavy rocket.
object | thing=AI chips | The plant in Ghent makes AI chips.
timeline | 2020=Acme opened a plant; 2024=closed it | Acme opened a plant in 2020 and closed it in 2024.
timeline | 2016=SpaceX landed a rocket; 2024=it built a tower | In 2016 SpaceX landed a rocket. In 2024, it built a tower.
"""


def rows(table: str) -> list[tuple[Scene, str]]:
    found = []
    for line in table.strip().splitlines():
        name, told, words = line.split(" | ")
        found.append((scene_from_pairs(name, told.split("; ")), words))
    return found


def of(card: Any) -> Scene:
    return scene_from(card.scene, {name: value for name, value in card.example.items() if name != "scene"})


# --- The rule


@pytest.mark.parametrize(("scene", "words"), [*rows(REVIEWER), *rows(CHEATS)])
def test_what_the_words_do_not_plainly_say_is_refused_in_a_sentence(scene: Scene, words: str) -> None:
    why = why_not(scene, words)
    assert why is not None
    assert (why[0].isupper() or why[0] == "“") and why.endswith((".", "”")) and len(why) <= 400
    with pytest.raises(CannotBeShown):
        drawn(scene, words)


def test_enough_was_tried() -> None:
    assert len(rows(REVIEWER)) >= 80 and len(rows(CHEATS)) >= 60 and len(rows(REAL)) >= 30


def test_how_much_of_what_is_honestly_said_can_be_drawn() -> None:
    """A measure, and not a goal: what is refused is shown whole as a plain graphic. When a change moves these numbers,
    write down the new ones, here and in the design."""
    assert sum(why_not(scene, words) is None for scene, words in rows(REAL)) == 11
    assert sum(why_not(scene, words) is None for scene, words in rows(PLAIN)) == 22


@pytest.mark.parametrize("word", "not never hardly almost allegedly might if would failed refused no zero".split())
@pytest.mark.parametrize("card", SCENES, ids=lambda card: card.scene)
def test_no_word_can_be_slipped_in(card: Any, word: str) -> None:
    """Between any two words, and before the first. Beside a thing a word can only say which one it is."""
    said = card.example_words.split()
    for at in range(len(said) + 1):
        for one in {word, word.capitalize()} if at == 0 else {word}:
            words = " ".join([*said[:at], one, *said[at:]])
            is_beside_a_thing = at > 0 and said[at - 1] == "the" and said[at] == "probe"
            assert is_beside_a_thing or why_not(of(card), words) is not None, words


def test_every_sentence_over_the_shot_has_to_be_understood() -> None:
    card = SCENES[0]
    assert why_not(of(card), f"{card.example_words} Birch has 40 shops.") is None
    for more in ("That is false.", "Is it true?", "It later said that this was an error.", "Birch laughed."):
        assert "not said plainly enough" in str(why_not(of(card), f"{card.example_words} {more}"))
        assert "not said plainly enough" in str(why_not(of(card), f"{more} {card.example_words}"))
    assert "no room" in str(why_not(of(card), card.example_words + "x" * MOST_LETTERS))


@pytest.mark.parametrize(
    ("quoted", "words", "whole"),
    [
        ("60 million", "Acme sold 60 million phones.", "60 million phones"),
        ("60 million phones", "Acme sold nearly 60 million phones.", "nearly 60 million phones"),
        ("60 gallons", "The rocket holds 60 gallons of cryogenic fuel.", "60 gallons of cryogenic fuel"),
        ("60 dollars", "It costs 60 dollars per day.", "60 dollars per day"),
        ("12%", "Prices rose by 12% in May.", "rose by 12%"),
    ],
)  # fmt: skip
def test_a_number_is_quoted_with_all_that_belongs_to_it(quoted: str, words: str, whole: str) -> None:
    assert why_not(scene_from("number", {"figure": quoted}), words) == f"“{quoted}” stands there as “{whole}”."
    assert drawn(scene_from("number", {"figure": whole}), words) == {"figure": whole}


@pytest.mark.parametrize(
    ("told", "words", "shares"),
    [
        (["2024=20 million dollars", "2026=60 million dollars"], SCENES[1].example_words, [1 / 3, 1]),
        (["Acme=2 thousand cars", "Birch=1,000 cars"], "Acme has 2 thousand cars and Birch has 1,000 cars.", [1, 0.5]),
        (["Acme=$1 billion", "Birch=$500 million"], "Acme has $1 billion, while Birch has $500 million.", [1, 0.5]),
        (["Oslo=40% of sales", "Rome=20% of sales"], "Oslo has 40% of sales and Rome has 20% of sales.", [1, 0.5]),
        (["2024=60 jobs", "2026=20 jobs"], "Demand fell from 60 jobs in 2024 to 20 jobs in 2026.", [1, 1 / 3]),
    ],
)  # fmt: skip
def test_columns_are_as_tall_as_their_numbers(told: list[str], words: str, shares: list[float]) -> None:
    items = drawn(scene_from_pairs("comparison", told), words)["items"]
    assert [f"{one['label']}={one['figure']}" for one in items] == told
    assert [one["share"] for one in items] == pytest.approx(shares)


def test_a_chart_has_a_line_over_dates_and_bars_for_the_rest() -> None:
    words = "Revenue was 20 cars in 2019, 40 cars in 2020 and 10 cars in 2023."
    line = drawn(scene_from_pairs("chart", ["2019=20 cars", "2020=40 cars", "2023=10 cars"]), words)
    assert line["form"] == "line" and [one["label"] for one in line["items"]] == ["2019", "2020", "2023"]
    assert [one["share"] for one in line["items"]] == pytest.approx([0.5, 1, 0.25])
    assert [one["along"] for one in line["items"]] == pytest.approx([0, 0.25, 1])  # as far apart as the years are
    places = {"India": 40, "Kenya": 30, "Peru": 20, "Chile": 15, "Ghana": 10}
    words = "Acme sold " + ", ".join(f"{count} cars in {place}" for place, count in places.items()) + "."
    bars = drawn(scene_from_pairs("chart", [f"{place}={count} cars" for place, count in places.items()]), words)
    assert bars["form"] == "bars" and [one["share"] for one in bars["items"]] == pytest.approx([1, 0.75, 0.5, 0.375, 0.25])


@pytest.mark.parametrize(
    ("told", "words", "says"),
    [
        (["Acme=60 cars", "Birch=20 cars", "Cedar=10 cars"], "Acme sold 60 cars, Birch sold 20 cars and Cedar sold 10 cars.",
         "Two to four numbers stand side by side in a `comparison`."),
        (["2024=60 cars", "2023=20 cars", "2022=10 cars"], "Acme sold 60 cars in 2024, 20 cars in 2023 and 10 cars in 2022.",
         "The dates have to be in their order"),
        (["1990=20 cars", "2023=35 cars", "2024=60 cars"], "Acme sold 20 cars in 1990, 35 cars in 2023 and 60 cars in 2024.",
         "Two of these dates lie too near each other beside the others to be drawn as far apart as they are."),
    ],
)  # fmt: skip
def test_what_a_chart_cannot_show_is_said(told: list[str], words: str, says: str) -> None:
    assert says in str(why_not(scene_from_pairs("chart", told), words))


def test_a_statement_is_read_whole_or_not_at_all() -> None:
    first, second = statements("In 2020 Acme opened a plant in Leeds and in May 2024 closed it.")
    assert (first.who, first.verb, first.what) == ("Acme", "opened", "a plant")
    assert (first.places, first.date) == (("in Leeds",), "2020")
    assert (second.who, second.verb, second.date) == ("Acme", "closed", "May 2024")
    assert first.happened == ("Acme opened a plant in Leeds", "opened a plant in Leeds")
    assert statements("Acme opened a plant in Leeds, or so it says.") == []


# --- The listing


def test_there_are_six_scenes_and_each_has_an_example_that_may_be_shown() -> None:
    assert [card.scene for card in SCENES] == ["number", "comparison", "chart", "orbit", "object", "timeline"]
    for card in SCENES:
        assert set(card.example) - {"scene"} == {one.name for one in card.parameters}
        assert why_not(of(card), card.example_words) is None


def test_what_each_scene_says_of_its_words_is_true() -> None:
    """The sentences that are quoted to whoever was refused can be drawn themselves."""
    for card in SCENES:
        for said in card.only_when.split("“")[1:]:
            assert statements(said.partition("”")[0]), said


def test_an_unknown_scene_and_wrong_parameters_are_told_in_a_sentence() -> None:
    with pytest.raises(ValueError, match="There is no scene “globe”. There are: number, comparison"):
        scene_from("globe", {})
    for parameters in ({}, {"figure": ""}, {"figure": "60", "more": "x"}, {"figure": "6" * 61}):
        with pytest.raises(ValueError, match="The scene “number” was told something wrong"):
            scene_from("number", parameters)
    with pytest.raises(ValueError, match="comparison"):
        scene_from("comparison", {"items": [{"label": "A", "figure": "60"}]})  # one alone compares nothing


def test_a_scene_can_be_typed_as_short_texts() -> None:
    typed = {
        "number": ["figure=more than 60 million phones"],
        "comparison": ["2024 = 20 million dollars", "2026=60 million dollars"],
        "chart": ["2022=20 million dollars", "2023=35 million dollars", "2024=60 million dollars"],
        "orbit": ["traveller=Europa Clipper", "centre=Jupiter"],
        "object": ["thing=Falcon Heavy rocket"],
        "timeline": ["October 2024=Europa Clipper launched", "March 2025=flew to Mars"],
    }
    assert [scene_from_pairs(name, pairs) for name, pairs in typed.items()] == [of(card) for card in SCENES]
    for name, pairs, says in (
        ("number", ["60 billion"], "form NAME=TEXT"),
        ("number", ["figure=1", "figure=2"], "given twice"),
        ("number", [], "wrong"),
        ("comparison", ["a=1"], "wrong"),
        ("globe", ["a=1"], "no scene"),
    ):
        with pytest.raises(ValueError, match=says):
            scene_from_pairs(name, pairs)


def test_the_listing_is_plain_json() -> None:
    assert [one["scene"] for one in json.loads(json.dumps(scenes_listed()))] == [card.scene for card in SCENES]
