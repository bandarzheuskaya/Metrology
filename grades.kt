// Оценки студентов и бонусы

// Параметр по значению (Int): функция получает копию числа
fun gradeOf(score: Int): String {
    var grade = ""
    if (score >= 90) {
        grade = "A"
    } else if (score >= 60) {
        grade = "B"
    } else {
        grade = "C"
    }
    return grade
}

// Параметр по значению (String) и параметр со значением по умолчанию (extra)
fun bonusFor(grade: String, extra: Int = 0): Int {
    var bonus = extra
    when (grade) {
        "A" -> bonus = bonus + 20
        "B" -> bonus = bonus + 10
        else -> bonus = bonus + 5
    }
    return bonus
}

// Массив по ссылке, только чтение
fun countAbove(scores: IntArray, limit: Int): Int {
    var count = 0
    for (i in 0 until scores.size) {
        if (scores[i] > limit) {
            count++
        }
    }
    return count
}

// Массив по ссылке, функция его изменяет
fun addBonus(scores: IntArray, bonus: Int) {
    for (i in 0 until scores.size) {
        scores[i] = scores[i] + bonus
    }
}

fun main() {
    val limit = readLine()!!.toInt()
    val scores = intArrayOf(95, 82, 67, 55)
    var total = 0

    for (i in 0 until scores.size) {
        val grade = gradeOf(scores[i])
        total += bonusFor(grade)
    }

    val above = countAbove(scores, limit)
    addBonus(scores, bonus = total)
    println("Выше лимита: $above, бонус: $total")
}
